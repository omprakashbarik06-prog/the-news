"""Stage 7 orchestration: the plan becomes pages.

Reads the stage 5 plan and the stage 6 copy, groups them into pages by section,
composes each page against the template library, and writes a page model as JSON.
Stage 9 renders that model; nothing here draws anything.

A story whose copy is longer than its page continues on the next one, which is
what ``pages_required`` from the editorial stage already told us to expect.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.layout.compose import StoryCopy, compose
from paperd.layout.templates import SECTION_ORDER
from paperd.store.models import Article, Media, PlanSlot, Story


@dataclass(slots=True)
class LayoutReport:
    pages: int = 0
    boxes: int = 0
    stories: int = 0
    words: int = 0
    sections: list[str] = field(default_factory=list)
    templates: dict[str, int] = field(default_factory=dict)
    low_density: list[str] = field(default_factory=list)
    unsigned_editorials: int = 0
    #: slots dropped because they arrived with no copy. Never a box on a page.
    empty_slots: list[str] = field(default_factory=list)
    model: list[dict] = field(default_factory=list)

    def summary(self) -> str:
        return (f"pages={self.pages} boxes={self.boxes} stories={self.stories} "
                f"words={self.words}")


def _section_rank(section: str) -> int:
    try:
        return SECTION_ORDER.index(section)
    except ValueError:
        return len(SECTION_ORDER)


def build(session: Session, *, edition_date: dt.date | None = None) -> LayoutReport:
    if isinstance(edition_date, str):
        edition_date = dt.date.fromisoformat(edition_date)
    report = LayoutReport()

    query = (
        select(PlanSlot, Story)
        .join(Story, Story.id == PlanSlot.story_id, isouter=True)
    )
    if edition_date is not None:
        query = query.where(PlanSlot.edition_date == edition_date)
    rows = session.execute(query.order_by(PlanSlot.page, PlanSlot.slot)).all()
    if not rows:
        return report

    # group by page, then by the section each page mostly carries
    # A slot with no copy becomes a box with a headline and nothing under it - the
    # reader sees a hole and the gate refuses the edition. Drop it here, at the point
    # where a box is made, so no upstream mistake can put one on a page.
    by_page: dict[int, list[tuple[PlanSlot, Story]]] = {}
    for slot, story in rows:
        if not (slot.copy_text or "").strip():
            report.empty_slots.append(
                f"p{slot.page} s{slot.slot}: story {slot.story_id} reached layout with "
                f"no copy")
            continue
        by_page.setdefault(int(slot.page or 1), []).append((slot, story))

    pages: dict[int, tuple[str, list[StoryCopy]]] = {}
    for number in sorted(by_page):
        entries = by_page[number]
        # The page carries the section its template declares, not whatever most of
        # its stories happen to be. Deriving it from the stories is how a continuation
        # page came to be labelled FRONT, and how a page labelled Technology carried
        # no technology at all.
        declared = None
        for slot, _ in entries:
            declared = getattr(slot, "page_section", None)
            if declared:
                break
        sections = Counter(slot.section or "national" for slot, _ in entries)
        section = declared or sections.most_common(1)[0][0]
        if number == 1:
            section = "front"
        copies = [
            StoryCopy(
                story_id=slot.story_id or 0,
                headline=(story.headline if story else "") or "",
                section=section,
                ci=float(slot.target_ci or 0.0),
                words=int(slot.copy_words or 0),
                byline=slot.copy_byline or "",
                dateline=slot.copy_dateline or "",
                text=slot.copy_text or "",
            )
            for slot, story in entries
        ]
        pages[number] = (section, copies)

    # attach a picture to each story's box, from the media manifest. Only an image
    # that passed the strict gate is stored with a local path, so an empty path means
    # there is nothing we are allowed to print - not that the lookup failed.
    for number, (section, copies) in pages.items():
        for copy in copies:
            candidates = session.execute(
                select(Media)
                .join(Story, Story.representative_id == Media.article_id)
                .where(Story.id == copy.story_id)
                .where(Media.local_path.is_not(None))
                .order_by(Media.width.desc())
                .limit(5)
            ).scalars().all()
            # the gate, not just "is there a file": an uncredited picture cannot run,
            # and neither can the publisher's own social card
            from paperd.ingest.media import MediaStore

            row = next((m for m in candidates if MediaStore.placeable(m)), None)
            if row is not None:
                # local_path is relative to the data directory; the renderer needs a
                # path it can open from anywhere
                from pathlib import Path as _Path

                from paperd.settings import Settings as _Settings

                media_root = _Path(_Settings().media_dir)
                stored = _Path(row.local_path or "")
                resolved = stored if stored.is_absolute() else media_root.parent / stored
                copy.image_path = str(resolved)
                copy.image_credit = row.credit or ""
                copy.image_caption = row.caption or ""
            else:
                # no local file, but the article did carry a picture: mark it held so
                # the page reserves the space and says why, instead of pretending the
                # story had no image
                held = session.execute(
                    select(Article.image_url)
                    .join(Story, Story.representative_id == Article.id)
                    .where(Story.id == copy.story_id)
                    .where(Article.image_url.is_not(None))
                    .limit(1)
                ).scalar()
                if held:
                    copy.image_path = f"held:{held}"
                    copy.image_credit = "photograph held"

    composed = compose(pages)
    report.pages = len(composed)
    for page in composed:
        data = page.as_dict()
        report.model.append(data)
        report.boxes += len(page.boxes)
        report.words += sum(b.words for b in page.boxes)
        report.templates[page.template] = report.templates.get(page.template, 0) + 1
        if page.section not in report.sections:
            report.sections.append(page.section)
        if page.density < 0.85:
            report.low_density.append(f"p{page.number} {page.section} at {page.density:.0%}")
        report.unsigned_editorials += sum(
            1 for b in page.boxes if page.section == "editorial" and not b.signed)
    report.stories = len({b.story_id for p in composed for b in p.boxes})
    report.sections.sort(key=_section_rank)
    return report


def write_model(model: list[dict], path) -> int:
    """Write the page model as JSON. Stage 9 renders it; nothing here draws."""
    payload = {"edition": dt.date.today().isoformat(), "pages": model}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return len(model)
