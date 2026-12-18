"""Hand-off to stage 2 (editorial).

The editorial stage must not know about SQLAlchemy, adapters or feeds. It reads
newline-delimited JSON: one story per line, body text included, ready to be
scored, trimmed to column length and placed on a page.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.store.models import Article, Source


@dataclass(slots=True)
class EditorialRecord:
    id: int
    title: str
    summary: str | None
    body_text: str
    word_count: int
    section: str
    section_confidence: float
    topics: list[str]
    publisher: str | None
    author: str | None
    url: str
    canonical_url: str
    image_url: str | None
    published_at: str | None
    fetched_at: str
    language: str
    source_key: str
    source_weight: float
    duplicate_of_id: int | None
    body_status: str
    lane: str = "aggregator"
    rights: str = "excerpt"
    personal_use: bool = False
    edition_date: str | None = None
    corroboration_count: int = 1
    #: stage 3 fields: which story this article belongs to, and how many outlets
    #: reported it. Null until `paperd cluster` has run.
    story_id: int | None = None
    story_headline: str | None = None
    corroboration: int = 1
    #: stage 4: what the story is about, and whether it is news today
    story_entities: list[str] = field(default_factory=list)
    novelty: str | None = None
    novelty_why: str | None = None
    previous_story_id: int | None = None


def _iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).isoformat()


def collect_records(
    session: Session,
    *,
    since: dt.datetime | None = None,
    sections: Iterable[str] | None = None,
    limit: int | None = None,
    include_duplicates: bool = False,
    min_words: int = 0,
) -> list[EditorialRecord]:
    query = (
        select(Article, Source)
        .join(Source, Article.source_id == Source.id)
        .order_by(Article.published_at.desc().nullslast(), Article.id.desc())
    )
    if since is not None:
        query = query.where(Article.published_at >= since)
    if sections:
        query = query.where(Article.section.in_(list(sections)))
    if not include_duplicates:
        query = query.where(Article.duplicate_of_id.is_(None))
    if min_words:
        query = query.where(Article.word_count >= min_words)
    if limit:
        query = query.limit(limit)

    from paperd.store.models import Story

    rows = session.execute(
        query.add_columns(Story.id, Story.headline, Story.corroboration,
                          Story.entities, Story.novelty, Story.novelty_why, Story.previous_story_id)
        .join(Story, Story.id == Article.story_id, isouter=True)
    ).all()

    records: list[EditorialRecord] = []
    for (article, source, story_id, story_headline, corroboration,
         story_entities, novelty, novelty_why, previous_story_id) in rows:
        records.append(
            EditorialRecord(
                id=article.id,
                title=article.title,
                summary=article.summary,
                body_text=article.body_text or "",
                word_count=article.word_count,
                section=article.section or "national",
                section_confidence=article.section_confidence,
                topics=list(article.topics or []),
                publisher=(article.raw or {}).get("publisher") or source.publisher or source.name,
                author=article.author,
                url=article.url,
                canonical_url=article.canonical_url,
                image_url=article.image_url,
                published_at=_iso(article.published_at),
                fetched_at=_iso(article.fetched_at) or "",
                language=article.language,
                source_key=source.key,
                source_weight=source.weight,
                duplicate_of_id=article.duplicate_of_id,
                body_status=article.body_status,
                lane=article.lane,
                rights=article.rights,
                personal_use=article.personal_use,
                edition_date=article.edition_date.isoformat() if article.edition_date else None,
                corroboration_count=article.corroboration_count,
                story_id=story_id,
                story_headline=story_headline,
                corroboration=corroboration if corroboration is not None else 1,
                story_entities=list(story_entities or []),
                novelty=novelty,
                novelty_why=novelty_why,
                previous_story_id=previous_story_id,
            )
        )
    return records


def story_coverage(records: Iterable[EditorialRecord]) -> tuple[int, int]:
    """(records carrying a story_id, total records).

    Export and clustering take a window each, and if those windows differ the
    older articles arrive with no story at all - indistinguishable downstream from
    a genuinely single-source item. Measured on a real run: clustering over 6h
    while exporting over 48h left 407 of 727 records unlinked. This is the check
    that makes such a mismatch visible instead of silent.
    """
    rows = list(records)
    return sum(1 for r in rows if r.story_id), len(rows)


class PersonalEditionRequired(RuntimeError):
    """Raised when personal-only material would leave the building."""


def assert_exportable(records: Iterable[EditorialRecord], *, personal_edition: bool) -> int:
    """Refuse to hand personal-only copy to a distributable edition.

    Sources with ``rights: personal_only`` exist because you pay for them and
    read them yourself. The export is the boundary where that could quietly stop
    being true, so it is checked here, not in a comment.
    """
    blocked = [r.id for r in records if r.personal_use]
    if blocked and not personal_edition:
        raise PersonalEditionRequired(
            f"{len(blocked)} article(s) are personal-use only; set PAPERD_PERSONAL_EDITION=1 "
            "or pass --personal-edition to export them"
        )
    return len(blocked)


def export_jsonl(records: Iterable[EditorialRecord], path: str | Path) -> int:
    """Write records as JSONL; returns the count written."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with p.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
            count += 1
    return count
