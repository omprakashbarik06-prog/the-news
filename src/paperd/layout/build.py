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

from paperd.layout.compose import StoryCopy, compose, compose_fixed, empty_page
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
    #: planned pages that no desk filed copy for. A fixed paper still prints them.
    empty_pages: list[str] = field(default_factory=list)
    #: True when the plan fixes the page count, so later stages must not reshape it
    fixed_pages: bool = False
    model: list[dict] = field(default_factory=list)

    def summary(self) -> str:
        return (f"pages={self.pages} boxes={self.boxes} stories={self.stories} "
                f"words={self.words}")


def _section_rank(section: str) -> int:
    try:
        return SECTION_ORDER.index(section)
    except ValueError:
        return len(SECTION_ORDER)


def _planned_pages() -> list[dict]:
    """The page plan as written in config/pages.yaml."""
    import yaml

    from paperd.settings import settings

    try:
        data = yaml.safe_load((settings.config_dir / "pages.yaml").read_text(
            encoding="utf-8")) or {}
    except Exception:
        return []
    return list(data.get("pages") or [])


def _plan_is_fixed() -> bool:
    """True when config/pages.yaml is a fixed plan rather than a shape to fill."""
    import yaml

    from paperd.settings import settings

    try:
        data = yaml.safe_load((settings.config_dir / "pages.yaml").read_text(
            encoding="utf-8")) or {}
    except Exception:
        return False
    return bool(data.get("fixed"))


#: What one page holds: eight columns of 19 inches. Leave a little for the headline
#: furniture and the gap between stories.
PAGE_BUDGET_CI = 8 * 19.0 * 0.97
#: the back page's generated furniture - never dropped
WIDGET_KINDS = {"sudoku", "markets", "weather", "onthisday", "digest", "picture"}


def _trim_boxes_to_page(page, report) -> None:
    """Drop the lowest-value boxes from a page until it fits.

    Widgets are never dropped - the Sudoku is the page's promise - and neither is the
    lead. What goes is the last brief, which is the story the page can most afford.
    """
    budget = PAGE_BUDGET_CI
    while sum(b.ci for b in page.boxes) > budget and len(page.boxes) > 1:
        # a story's kind is "standard" or "brief"; the furniture's kinds are named
        droppable = [b for b in page.boxes if b.kind not in WIDGET_KINDS]
        if len(droppable) <= 1:
            break
        victim = min(droppable, key=lambda b: b.ci)
        page.boxes.remove(victim)
        report.empty_slots.append(
            f"p{page.number} {victim.slot}: dropped to fit the page "
            f"({victim.ci:.0f} ci over budget)")


def _fit_to_page(copies: list[StoryCopy]) -> list[StoryCopy]:
    """Trim a page's copies to its capacity, keeping the widgets and the longest reads."""
    widgets = [c for c in copies if c.kind]
    stories = sorted((c for c in copies if not c.kind), key=lambda c: -c.ci)
    widget_ci = sum(c.ci for c in widgets)
    kept: list[StoryCopy] = []
    running = widget_ci
    for copy in stories:
        if running + copy.ci > PAGE_BUDGET_CI:
            continue
        kept.append(copy)
        running += copy.ci
    # Widgets go FIRST, not last. The packer places in order and drops what will not
    # fit; with the furniture at the end the Sudoku, the weather and the markets were
    # the first things overboard on a page that had run out of room - and they are the
    # page's promise, not its filler. They sit at the top of the back page instead.
    return widgets + kept


def _back_page_copies(edition_date, session=None) -> list[StoryCopy]:
    """The back page's furniture, read from a file - never imported.

    This used to do ``from paperd.widgets import build_page``. Three times that import
    reached a build without the package beside it, and three times the whole LAYOUT
    stage died: no edition at all, from an optional page of weather and a puzzle. A
    guard around the call does not help when the import itself is what fails.

    So the dependency is a FILE now. ``paperd widgets`` writes ``data/page16.json``
    before the layout runs; the layout reads it if it is there and carries on if it is
    not. A missing file is one caught OSError. There is nothing left to import.
    """
    import datetime as dt
    import json
    from pathlib import Path

    from paperd.settings import settings

    # datetime subclasses date, so `isinstance(x, dt.date)` is true for both - and
    # .isoformat() on a datetime appends a time. The freshness check then compared
    # "2026-12-18T00:00:00" against "2026-12-18" and threw away a perfectly good file,
    # which is why page 16 printed without its weather, markets or puzzle.
    if isinstance(edition_date, dt.datetime):
        day = edition_date.date()
    elif isinstance(edition_date, dt.date):
        day = edition_date
    else:
        day = dt.date.today()
    # next to the media the rest of the run uses, so one directory holds the edition
    path = Path(settings.media_dir).parent / "page16.json"
    try:
        page = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        # no widgets were built for this run: the page prints with its stories and the
        # fill measure reports the difference
        return []
    if str(page.get("edition") or "") not in ("", day.isoformat()):
        # a stale file from a previous edition is worse than none
        return []

    out: list[StoryCopy] = []
    for i, block in enumerate(page.get("blocks") or []):
        out.append(StoryCopy(
            story_id=-(i + 1),                 # negative: not a story, and never joins one
            headline=block.get("heading") or "",
            section="back",
            ci=float(block.get("ci") or 4.0),
            words=len((block.get("text") or "").split()),
            byline=block.get("byline") or "",
            dateline=block.get("source") or "",
            text=block.get("text") or "",
            kind=block.get("kind") or "",
            grid=(block.get("extra") or {}).get("puzzle") or [],
        ))
    return out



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

    # ---- the back page's furniture ------------------------------------------------
    # Weather, markets, On This Day, the digest and the Sudoku are not stories: they are
    # generated at build time and handed to the composer as ordinary slots, so the page
    # flows, measures and gates like every other page. A widget that cannot answer is
    # left out; the Sudoku never is.
    # A back page may have no editorial slots at all - it is furniture and a column,
    # not a desk. Give it an entry so the widgets have somewhere to go.
    if not any(section == "back" for section, _ in pages.values()):
        for planned in _planned_pages():
            if str(planned.get("section")) == "back":
                pages[int(planned["page"])] = ("back", [])
                break
    for number, (section, copies) in list(pages.items()):
        if section == "back":
            copies.extend(_back_page_copies(edition_date, session))
            # A fixed page holds what it holds. The editorial happily allocates eleven
            # slots to the back page and they came to 207 column-inches on a 152-inch
            # page - the boxes overflowed and the renderer clipped them. Keep the
            # reading matter that fits, longest first, and let the furniture sit under
            # it: the widgets are cheap and the stories are what the page is for.
            copies[:] = _fit_to_page(copies)

    # A plan that declares itself fixed is printed as written: one page per entry, in
    # order. Otherwise the composer decides how many pages each section needs.
    if _plan_is_fixed():
        # every planned page is printed, in plan order, whether or not a desk filed
        # copy for it. A fixed paper that quietly loses its Courts page is not fixed.
        composed = compose_fixed(pages)
        present = {pg.number for pg in composed}
        for planned in _planned_pages():
            if int(planned["page"]) not in present:
                composed.append(empty_page(int(planned["page"]),
                                           str(planned.get("section") or "news")))
                report.empty_pages.append(
                    f"p{planned['page']} {planned.get('name')}: no copy filed")
        composed.sort(key=lambda pg: pg.number)
        report.fixed_pages = True
        # The composer sizes each box to its copy at the width it ends up with, so a
        # page can come out heavier than the copies suggested. Trim the back page after
        # packing, not before: the briefs go first, the widgets stay.
        for pg in composed:
            if pg.section == "back":
                _trim_boxes_to_page(pg, report)
    else:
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


def write_model(model: list[dict], path, *, fixed: bool = False) -> int:
    """Write the page model as JSON. Stage 9 renders it; nothing here draws."""
    payload = {"edition": dt.date.today().isoformat(), "pages": model}
    if fixed:
        # recorded so every later stage knows the page count is a promise, not a
        # result: autofit must not drop an empty planned page, and the renderer must
        # draw all fifteen.
        payload["fixed_pages"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return len(model)
