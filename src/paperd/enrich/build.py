"""Stage 4 orchestration: attach entities to stories and score their novelty.

Runs after clustering, because novelty is a property of a *story*, not of an
article: five outlets running the same arrest is one event, and it is that event
which was or was not in yesterday's paper.

Idempotent for an edition - the same run twice produces the same verdicts.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.cluster.entities import extract_entities
from paperd.cluster.stories import entity_frequencies
from paperd.enrich import novelty as nv
from paperd.store.models import Article, Story

#: Keep the stored entity list short and useful: rare names first, figures kept.
MAX_STORED_ENTITIES = 24


@dataclass(slots=True)
class EnrichReport:
    stories: int = 0
    new: int = 0
    followup: int = 0
    repeat: int = 0
    with_entities: int = 0
    dry_run: bool = False
    examples: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"stories={self.stories} new={self.new} followup={self.followup} "
                f"repeat={self.repeat} entities={self.with_entities}")


def _story_entities(session: Session, story_id: int) -> set[str]:
    """Union of the entities in every article of the story, headline and lead only.

    Members of one story carry near-identical leads, so the union adds little cost
    and catches the case where only one outlet named the district or the official.
    """
    rows = session.execute(
        select(Article.title, Article.summary).where(Article.story_id == story_id)
    ).all()
    entities: set[str] = set()
    for title, summary in rows:
        entities |= extract_entities(f"{title or ''} {summary or ''}")
    return entities


def _rank_entities(entities: set[str], df: dict[str, int]) -> list[str]:
    """Rarest first - a district name identifies a story better than "india"."""
    return sorted(entities, key=lambda e: (df.get(e, 0), e))[:MAX_STORED_ENTITIES]


def build(session: Session, *, edition_date: dt.date | None = None,
          lookback: dt.timedelta = nv.LOOKBACK, dry_run: bool = False) -> EnrichReport:
    if isinstance(edition_date, str):
        edition_date = dt.date.fromisoformat(edition_date)
    report = EnrichReport(dry_run=dry_run)

    query = select(Story)
    if edition_date is not None:
        query = query.where(Story.edition_date == edition_date)
    current = session.scalars(query.order_by(Story.id)).all()
    if not current:
        return report
    report.stories = len(current)

    # entities for the current edition
    entities_by_story = {s.id: _story_entities(session, s.id) for s in current}

    # document frequency across this edition, so rarity is local to the day
    class _V:  # minimal shim for entity_frequencies
        __slots__ = ("entities",)

        def __init__(self, ents):
            self.entities = ents

    df = entity_frequencies([_V(e) for e in entities_by_story.values()])
    total = len(current)

    # prior coverage: stories from earlier editions inside the lookback
    horizon = None
    if edition_date is not None:
        horizon = edition_date - lookback
        previous_rows = session.scalars(
            select(Story)
            .where(Story.edition_date < edition_date)
            .where(Story.edition_date >= horizon)
            .order_by(Story.id)
        ).all()
    else:
        previous_rows = []
    previous = [
        nv.StoryFacts(id=s.id, entities=set(s.entities or []), published_at=s.created_at,
                      edition_date=s.edition_date)
        for s in previous_rows
    ]

    for story in current:
        ents = entities_by_story[story.id]
        story.entities = _rank_entities(ents, df)
        if ents:
            report.with_entities += 1

        newest = session.execute(
            select(Article.published_at)
            .where(Article.story_id == story.id)
            .order_by(Article.published_at.desc().nullslast())
            .limit(1)
        ).scalar_one_or_none()

        verdict, previous_id, score, why = nv.classify(
            nv.StoryFacts(id=story.id, entities=ents, published_at=newest,
                          edition_date=story.edition_date),
            previous, df=df, total=total,
        )
        story.novelty = verdict
        story.previous_story_id = previous_id
        story.novelty_score = round(score, 3)
        story.novelty_why = why

        if verdict == nv.NEW:
            report.new += 1
        elif verdict == nv.FOLLOWUP:
            report.followup += 1
            if len(report.examples) < 5:
                report.examples.append(f"followup: {story.headline[:56]} - {why}")
        else:
            report.repeat += 1
            if len(report.examples) < 8:
                report.examples.append(f"repeat: {story.headline[:56]}")

    if not dry_run:
        session.commit()
    return report
