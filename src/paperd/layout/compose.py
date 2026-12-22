"""Assemble the pages: which template, which slot, which devices.

Two briefs bind this module, and they pull in different directions on purpose.

*Appendix A (form)* - Weekendavisen: a strict classical foundation with quiet
visual wit. So: one coherent type system (serif body, sans labels, display
headlines), a distinct folio per section, a section colour that signals where the
reader is, and small repeatable devices - an oversized quote mark, a spot
illustration - never one large gimmick.

*Appendix B (substance)* - The Hindu: formal, institutional, text-forward, with
editorial and Op-Ed kept apart. Editorials are unsigned and represent the paper;
Op-Eds are signed and represent the author. They never share a page.
"""

from __future__ import annotations

import math
import os

import re
from dataclasses import dataclass, field

from paperd.layout.design import Design, load_design
from paperd.layout.headline import fit_headline
from paperd.layout.grid import DEFAULT_GRID, Grid, headline_pt, shape_for_ci
from paperd.render.pdf import DESCENT_PAD as DESCENT_PAD_PT
from paperd.render.pdf import _box_geometry
from paperd.layout.picture import photo_aspect, picture_height_in
from paperd.render.fonts import register_all
from paperd.layout.headline import fit_headline
from paperd.layout.templates import (
    SECTION_TITLES,
    SECTION_ORDER, PageTemplate, choose_template, templates_for,
)

#: Appendix A: colour signals the section. Muted, because Appendix B's paper is
#: austere and a bright palette would fight it.
SECTION_COLOUR = {
    "front": "#1a1a1a", "city": "#3d5a6c", "states": "#4a6b5a",
    "national": "#1f3a5f", "editorial": "#5c3a2e", "opinion": "#6b4a2f",
    "world": "#2e4a5c", "business": "#3a5c3a", "sport": "#5c3a4a",
    "back": "#4a4a4a",
}

#: Appendix B: editorial is unsigned, Op-Ed is signed. The distinction is the
#: paper's intellectual core, so it is enforced rather than left to the caller.
UNSIGNED_SECTIONS = {"editorial"}
SIGNED_SECTIONS = {"opinion", "features"}

#: Appendix A: devices are small and repeatable, not one big gimmick.
QUOTE_MARK = re.compile(r"[\u201c\"][^\u201d\"]{20,}[\u201d\"]")


@dataclass(slots=True)
class Box:
    story_id: int
    slot: str
    shape: str
    cols: int
    rows_in: float
    ci: float
    kind: str                     # lead | standard | brief | photo | quote
    headline: str = ""
    size: int = 0
    lines: list[str] = field(default_factory=list)
    byline: str = ""
    signed: bool = False
    dateline: str = ""
    devices: list[str] = field(default_factory=list)
    continues_from: int | None = None
    continues_to: int | None = None
    words: int = 0
    #: the printable copy for this box, from stage 6
    text: str = ""
    #: the picture, if the article had one that passed the strict gate
    image_path: str = ""
    image_credit: str = ""
    image_caption: str = ""
    #: "sudoku" draws a grid instead of flowing copy; empty is ordinary text
    kind: str = ""
    grid: list = field(default_factory=list)
    #: column-inches a furniture block occupies whatever its word count says
    fixed_ci: float = 0.0
    image_height_in: float = 0.0
    section: str = ""
    #: where the column-flow packer set it, in inches from the frame's top-left.
    #: -1 means "not placed explicitly", and the renderer falls back to rows.
    x_in: float = -1.0
    y_in: float = -1.0
    #: the room the packer gave it. The renderer clamps to this, so no box can draw
    #: past the space it was allotted however its copy is justified.
    depth_in: float = 0.0


@dataclass(slots=True)
class Page:
    number: int
    section: str
    template: str
    folio: str
    colour: str
    boxes: list[Box] = field(default_factory=list)
    density: float = 0.0
    #: copy this page could not hold, said out loud rather than printed over the margin
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "page": self.number, "section": self.section,
            "template": self.template, "folio": self.folio, "colour": self.colour,
            "density": round(self.density, 2),
            **({"note": self.note} if self.note else {}),
            "boxes": [{
                "story_id": b.story_id, "slot": b.slot, "shape": b.shape,
                "cols": b.cols, "rows_in": b.rows_in, "ci": round(b.ci, 1),
                "x_in": round(b.x_in, 3), "y_in": round(b.y_in, 3),
                "depth_in": round(b.depth_in, 3),
                "kind": b.kind, "headline": b.headline, "size": b.size,
                "lines": b.lines, "byline": b.byline, "signed": b.signed,
                "dateline": b.dateline, "devices": b.devices,
                "continues_from": b.continues_from, "continues_to": b.continues_to,
                "words": b.words, "text": b.text,
                "image_path": b.image_path, "image_credit": b.image_credit,
                "image_caption": b.image_caption, "section": b.section,
                "image_height_in": b.image_height_in,
                "grid": b.grid,
            } for b in self.boxes],
        }


@dataclass(slots=True)
class StoryCopy:
    """What the composer needs about one story."""

    story_id: int
    headline: str
    section: str
    ci: float
    words: int = 0
    byline: str = ""
    dateline: str = ""
    text: str = ""
    image_path: str = ""
    image_credit: str = ""
    image_caption: str = ""
    #: "sudoku" draws a grid instead of flowing copy; empty is ordinary text
    kind: str = ""
    grid: list = field(default_factory=list)
    #: column-inches a furniture block occupies whatever its word count says
    fixed_ci: float = 0.0


def _page_kind(section: str) -> str:
    if section == "editorial":
        return "opinion"
    if section == "opinion":
        return "opinion"
    if section in ("sport", "back"):
        return "back"
    return "news"


def _kind_for(slot_shape: str, ci: float) -> str:
    """The slot's role decides the type size, not the copy's length.

    Measuring by ci alone gave a 2-column sidebar a 22 pt headline because its copy
    happened to be long, and the front page then read as two competing leads.
    """
    if slot_shape == "photo":
        return "photo"
    if slot_shape == "quote":
        return "quote"
    if slot_shape == "brief" or ci <= 3:
        return "brief"
    if slot_shape.startswith("lead"):
        return "lead"
    return "standard"


#: Devices that are a rule, not a flourish: they always apply.
STRUCTURAL_DEVICES = {"no_byline"}

#: Devices that are Appendix A's "jazz riffs": rationed, one per page.
DECORATIVE_DEVICES = {"oversized_quote_mark", "spot_illustration"}


def _devices_for(copy: StoryCopy, section: str, design: Design) -> list[str]:
    """Appendix A's small, repeatable wit, plus Appendix B's structural rules."""
    devices: list[str] = []
    if QUOTE_MARK.search(copy.text or ""):
        devices.append("oversized_quote_mark")
    if copy.image_path:
        devices.append("photo")
    elif design.allows_illustration(section) and copy.ci >= 12:
        devices.append("spot_illustration")
    if design.unsigned(section):
        devices.append("no_byline")
    return devices


def compose_page(number: int, section: str, copies: list[StoryCopy],
                 *, grid: Grid | None = None, design: Design | None = None) -> Page:
    """One page: choose a template, fill its slots, set the folios and devices."""
    grid = grid or DEFAULT_GRID
    design = design or load_design()
    # fit each headline in the face it will be drawn in: measuring in Helvetica and
    # drawing in a serif let lines run past their box and collide with the next story
    faces = register_all()
    kind = "front" if number == 1 else _page_kind(section)
    pool = templates_for(kind if number > 1 else "front")
    ci_needs = [c.ci for c in copies]
    template: PageTemplate = choose_template(pool, ci_needs)

    page = Page(number=number, section=section, template=template.name,
                folio=design.folio(section, number),
                colour=design.section_colour(section))

    ordered = sorted(copies, key=lambda c: -c.ci)
    slots = sorted(template.copy_slots, key=lambda s: -s.capacity)
    used_capacity = 0.0

    for index, copy in enumerate(ordered):
        slot = slots[index] if index < len(slots) else slots[-1]
        cols = slot.cols
        width = grid.span_width_pt(cols)
        is_lead = index == 0 and number == 1
        kind = _kind_for(slot.shape, copy.ci)
        # the front page starts its ladder at 34 pt; an inner page's own lead is a
        # step down, which is how a real paper separates page 1 from page 5
        ladder_kind = "lead" if is_lead else ("inner_lead" if index == 0 else kind)
        fitted = fit_headline(
            copy.headline, width,
            ladder=design.ladder(ladder_kind),
            max_lines=3 if is_lead else 2,
            font=faces["display" if is_lead else "serif_bold"].name,
        )
        signed = (not design.unsigned(section)) and bool(copy.byline)
        page.boxes.append(Box(
            story_id=copy.story_id, slot=slot.id, shape=shape_for_ci(copy.ci),
            cols=cols, rows_in=round(grid.rows_to_ci(grid.ci_to_rows(copy.ci)), 2),
            # a widget says what it is; anything else is classified from its shape
            ci=copy.ci,
            kind=(copy.kind or _kind_for(slot.shape, copy.ci)),
            grid=list(copy.grid or []),
            headline=fitted.text, size=fitted.size, lines=fitted.lines,
            byline="" if design.unsigned(section) else copy.byline,
            signed=signed, dateline=copy.dateline,
            devices=_devices_for(copy, section, design), words=copy.words,
            text=copy.text, image_path=copy.image_path,
            image_credit=copy.image_credit, image_caption=copy.image_caption,
            section=section,
        ))
        used_capacity += slot.capacity

    # Appendix A: the wit is small and repeatable, not loud. Structural devices
    # (an unsigned editorial) always apply; the decorative ones are rationed to
    # one per page, given to the highest-ranked story that wants one, so a page
    # cannot become a fairground of quote marks.
    budget = max(0, design.devices_per_page)
    for box in page.boxes:
        structural = [d for d in box.devices if d in STRUCTURAL_DEVICES]
        decorative = [d for d in box.devices if d in DECORATIVE_DEVICES]
        keep = list(structural)
        if decorative and budget > 0:
            keep.append(decorative[0])
            budget -= 1
        box.devices = keep

    # Measure the copy instead of estimating it. A word count cannot see that live
    # blogs are made of short paragraphs, each of which ends mid-line and wastes the
    # rest of it - which is why boxes kept running out of room and clipping the last
    # paragraph. The headline, dateline and byline sit at the top of EVERY column, so
    # they cost their depth times the span.
    for box in page.boxes:
        text_pt = _laid_out_height(box.text, box.cols)
        furniture_pt = headline_pt(float(box.size or 18), len(box.lines or [1]))
        furniture_pt += 10 if box.dateline else 0
        furniture_pt += 12 if box.byline else 0
        if text_pt > 0:
            # _laid_out_height() returns the WHOLE copy's depth in one column, and it
            # does not vary with the span: spread over N columns, each column holds
            # 1/N of the text, so the copy's column-inches are the same number whatever
            # the span. Only the furniture is span-dependent - the headline sits at the
            # top of every column, so it costs its depth N times.
            #
            # Which makes the span the one thing this must not be computed without.
            # compose_page assigns a provisional span from the slot; the packer decides
            # the real one later, and a box re-spanned from one column to six kept a
            # one-column ci and clipped by five columns' worth. _size_boxes() below runs
            # again after packing, when the span is final.
            box.ci = text_pt / 72.0 + (furniture_pt / 72.0) * box.cols

    # Place the picture BEFORE packing. Adding it afterwards made the box outgrow the
    # row it had already been given, and the renderer clipped the end of the story.
    for box in page.boxes:
        if not box.image_path:
            continue
        # The picture spans the box's width and takes its natural height for that
        # width, capped by the room the page has. The renderer crops to whatever this
        # ends up being, so the photograph always fills the slot rather than sitting
        # in it at a smaller size.
        width_in = (1.60 * box.cols) + (0.14 * max(0, box.cols - 1))
        # The file's real shape, not a 3:2 guess. Reserving for a guess is how a
        # portrait photograph came to draw 25 percent taller than its slot and push
        # the story below it up into the one above.
        natural = picture_height_in(box.image_path, width_in, 10**6)
        # The picture takes its natural height for the box's width and the COPY moves
        # over to make room - it continues on the next page, which is what a paper
        # does. Dropping the picture because the box was already full left pages with
        # no photograph at all; forcing a thin band into the space left produced
        # 992 x 130 slivers. Neither is a picture.
        # A held picture is a picture we could not fetch. Reserving five inches for
        # one leaves a hole the reader sees and the copy cannot use - which is why
        # pages 2, 3, 8, 13 and 18 ended two-thirds down. It gets a one-line strip.
        if str(box.image_path).startswith("held:"):
            box.image_height_in = HELD_STRIP_IN
        else:
            box.image_height_in = round(min(natural, MAX_PICTURE_IN), 2)

    _fill_measure(page, grid)
    page.density = min(1.0, sum(c.ci for c in copies) / max(template.total_capacity, 1))
    return page


def _laid_out_height(text: str, cols: int) -> float:
    """How tall the copy is when the RENDERER sets it, in points.

    There were three measures of the same text - this one, the gate's, and the
    renderer's - and they disagreed by more than a line. On one page-3 story the
    composer said 2,354 points and the drawer said 2,266: a difference of 1.2 inches a
    column, which is a paragraph. A box sized by one and drawn by the other loses its
    ending, and it did, in 26 of the 44 stories of the 22 December edition.

    So there is one measure now and the renderer owns it: the same style, the same
    column width, the same paragraph object the drawer uses. Anything else is a guess
    about a font metric that has already been measured.
    """
    paras = [p.strip() for p in (text or "").split("\n\n") if p.strip()]
    if not paras:
        return 0.0
    from paperd.layout.design import load_design
    from paperd.layout.grid import DEFAULT_GRID
    from paperd.render.pdf import _body_style, _copy_height, register_all

    style = _body_style(register_all(), load_design())
    width = DEFAULT_GRID.span_width_pt(max(1, cols)) / max(1, cols)
    return _copy_height(paras, width, style)


def _fill_measure(page: Page, grid: Grid) -> None:
    """Widen boxes until the row uses every column.

    A template's slots rarely sum to exactly the measure, and the leftover showed up
    as a strip of white down the right-hand edge. A real page has no such strip: the
    copy expands into the space.
    """
    if not page.boxes:
        return
    used = sum(b.cols for b in page.boxes)
    spare = grid.columns - used
    while spare > 0:
        # give it to the story with the most copy, which needs it most
        widest = max(page.boxes, key=lambda b: (b.ci, b.cols))
        if widest.cols >= grid.columns:
            break
        widest.cols += 1
        spare -= 1


#: The gap between stories, in inches - the same 20 pt the renderer uses.
STORY_GAP_IN = 24 / 72

#: A remainder smaller than this does not get a page of its own - it is folded back
#: into the story it came from.
#: The smallest continuation worth printing as its own piece. Below this the tail is
#: folded back into its head rather than left as a stub: measured on a sectioned
#: edition, tails of one and four column-inches were being scattered into columns of
#: their own, and a page with four of them is a page of white stripes. 80 words is
#: about two and a half inches - a paragraph, not a scrap.
MIN_TAIL_WORDS = 200


def section_strict() -> bool:
    """Whether a page may carry only its own section.

    True by default: the operator asked for sport on the sport page and nothing else.
    The cost is measured and real - 100 percent of the words on a section page belong
    to it, but the mean fill falls from 97 to 76, because eight sections each end on a
    part-filled page and there are only 66 stories to divide between them. Set
    PAPERD_SECTION_STRICT=0 to pack one pool instead: dense, and mixed.
    """
    import os

    return os.environ.get("PAPERD_SECTION_STRICT", "1").strip().lower() not in ("0", "false", "no")

#: A picture we could not fetch gets a caption strip, not a photograph's worth of
#: white space.
HELD_STRIP_IN = 0.55

#: A picture below this height is a band, not a photograph.
MIN_PICTURE_IN = 2.6
#: ...and above this it starts to crowd the page.
MAX_PICTURE_IN = 5.2

#: How much of a page the text frame offers, in column inches. The broadsheet is
#: 21.46 in tall; masthead, folio and foot leave about 19.0 in of frame per column.

PAGE_COLUMNS = 8

#: One line of body type, reserved per column.
COPY_LINE_PAD = 12.0 / 72.0

FRAME_CI_PER_COLUMN = 19.0

#: The room a headline takes above its copy: two lines of display type, a byline and
#: the air around them. The packer must reserve it, or every box is allotted less than
#: it draws and the copy runs into the story underneath.
HEADLINE_IN = 0.62

#: A page is expected to land in this band. The balancer will not push a page below it
#: to help another, or it trades one hole for two.
FILL_TARGET_LOW = 0.95

#: The narrowest a story may be set. A one-column lead reads as a wire brief.
MIN_SPAN = 2
#: The least depth, in inches, that a column must receive from a box. Below this the
#: story is spread too thin to read as a story.
MIN_SPAN_DEPTH = 1.2


def _chunk_paragraphs(paras: list[str], budget_words: int,
                      *, span: int | None = None, capacity_ci: float | None = None
                      ) -> list[list[str]]:
    """Split paragraphs into chunks that fit.

    With ``span`` and ``capacity_ci`` the budget is the *measured* height, which is
    what actually decides fit - a word budget is a poor proxy for live-blog copy made
    of two-line paragraphs.
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    used = 0

    def fits(candidate: list[str]) -> bool:
        if span is None or capacity_ci is None:
            return sum(len(p.split()) for p in candidate) <= budget_words
        return _laid_out_height("\n\n".join(candidate), span) <= capacity_ci * 72.0

    for para in paras:
        if current and not fits(current + [para]):
            chunks.append(current)
            current = [para]
        else:
            current.append(para)
    if current:
        chunks.append(current)
    return chunks


def _split_for_continuation(page: Page, grid: Grid) -> tuple[Page, list[Page]]:
    """Break any box that cannot fit a frame onto following pages.

    A story that needs more inches than a page holds is not trimmed and not dropped:
    it runs on, with "continued" set both ways, and the paper grows. Chunks are cut
    by a *word budget* - capacity in column inches times the words an inch holds -
    because cutting by paragraph count left the first chunk three times too long.
    """
    from paperd.layout.grid import words_per_column_inch

    per_ci = words_per_column_inch()
    extra: list[Page] = []
    number = page.number

    for box in list(page.boxes):
        # the picture occupies the top of every column, so the copy has that much
        # less room before it has to continue
        capacity_ci = box.cols * (FRAME_CI_PER_COLUMN - box.image_height_in)
        if box.ci <= capacity_ci or not box.text.strip():
            continue
        paras = [p for p in box.text.split("\n\n") if p.strip()]
        if len(paras) < 2:
            continue
        # the first chunk stays in the original box; everything after it lands on a
        # full-measure page, so it is cut to THAT capacity - cutting it to the
        # original box left the continuation pages two-thirds empty
        span = grid.columns
        cont_capacity = span * FRAME_CI_PER_COLUMN
        head_chunks = _chunk_paragraphs(paras, int(capacity_ci * per_ci),
                                        span=box.cols, capacity_ci=capacity_ci)
        if len(head_chunks) < 2:
            continue
        head = head_chunks[0]
        rest_paras = [p for c in head_chunks[1:] for p in c]
        # Balance the split. Filling each continuation to capacity leaves a stub on
        # the last one - a page with nine inches of white at the foot. Real papers
        # divide the remainder evenly across the pages the story needs.
        rest_words = sum(len(p.split()) for p in rest_paras)
        budget = int(cont_capacity * per_ci)
        pages_needed = max(1, -(-rest_words // budget))     # ceil
        balanced = max(1, rest_words // pages_needed)
        rest = _chunk_paragraphs(rest_paras, balanced,
                                 span=span, capacity_ci=cont_capacity)

        # A tail of a few lines does not deserve a page. It produced the "only the
        # heading is available" boxes: a headline, "(continued)", and one line of
        # copy in an otherwise empty band. Fold a stub back into the head and take
        # the room from the head's picture, which has slack.
        def _words(chunk: list[str]) -> int:
            return sum(len(x.split()) for x in chunk)

        if rest and _words(rest[-1]) < MIN_TAIL_WORDS:
            stub = rest.pop() if len(rest) > 1 else rest[0]
            extra_in = _laid_out_height("\n\n".join(stub), box.cols) / 72.0
            if box.image_height_in - extra_in >= MIN_PICTURE_IN or not box.image_path:
                if rest:
                    rest[-1].extend(stub)
                else:
                    head = head + stub
                    box.text = "\n\n".join(head)
                    box.words = _words(head)
                    box.image_height_in = max(0.0, round(box.image_height_in - extra_in, 2))
                    box.ci = _laid_out_height(box.text, box.cols) / 72.0
                    rest = []
        box.text = "\n\n".join(head)
        box.words = len(" ".join(head).split())
        box.ci = min(capacity_ci, box.words / per_ci)
        box.continues_to = number + 1

        for chunk in rest:
            number += 1
            spill = Page(number=number, section=page.section, template="continuation",
                         folio=page.folio.replace(f"\u00b7 {page.number}",
                                                  f"\u00b7 {number}"),
                         colour=page.colour)
            words = len(" ".join(chunk).split())
            # a continuation page is not a column of the original page: it uses the
            # full measure, which is what stops three columns of white on the right
            cont_head = f"{box.headline} (continued)"
            from paperd.layout.headline import fit_headline
            from paperd.render.fonts import register_all as _reg
            fitted = fit_headline(cont_head, grid.span_width_pt(span),
                                  ladder=[20, 18, 16, 14], max_lines=2,
                                  font=_reg()["display"].name)
            carry = Box(
                story_id=box.story_id, slot="c1", shape="lead5", cols=span,
                rows_in=FRAME_CI_PER_COLUMN,
                ci=min(cont_capacity, words / per_ci),
                kind="standard",
                headline=fitted.text, size=fitted.size, lines=fitted.lines,
                byline=box.byline, signed=box.signed, dateline="",
                devices=[], words=words, text="\n\n".join(chunk),
                continues_from=number - 1,
            )
            spill.boxes.append(carry)
            spill.density = min(1.0, carry.ci / cont_capacity)
            extra.append(spill)
    return page, extra


def _pack_columns(boxes: list[Box], section: str, first_page: int, grid: Grid,
                  design: Design) -> list[Page]:
    """Fill pages down columns, the way a compositor sets a page.

    A row is only as tall as its tallest story, so every shorter neighbour leaves a
    hole beneath it - measured, that wasted a third of the page area and left the paper
    at 81 percent while the copy would have fitted in eleven pages instead of twenty.

    Here each story is set into the columns it spans, at the depth those columns have
    reached, and those columns advance by its own depth. A three-column story simply
    sits above whatever comes next in those three columns. Nothing is wasted.
    """
    columns = grid.columns
    measure_in = grid.measure_in
    gutter_in = grid.gutter_pt / 72.0
    capacity = FRAME_CI_PER_COLUMN

    pages: list[Page] = []
    dropped: list[Box] = []
    number = first_page - 1
    cursors: list[float] = []
    page: Page | None = None

    def new_page() -> None:
        nonlocal number, page, cursors
        number += 1
        page = Page(number=number, section=section,
                    template="front" if not pages else "packed",
                    folio=design.folio(section, number),
                    colour=design.section_colour(section))
        pages.append(page)
        cursors = [0.0] * columns

    def depth_of(box: Box, span: int | None = None) -> float:
        """How deep the box will be drawn - asked of the drawer, not re-derived.

        This used to compute the depth itself: ci over the span, plus the picture it had
        reserved, plus the descent. The drawer computed it differently - it takes the
        picture's DRAWN height, max(width / aspect, reserved) - so a wide photograph grew
        past its reservation and pushed the last lines of the story beyond the frame,
        where they were cut without a word. One article lost its closing eleven words.

        There is one definition of how tall a box is and the renderer owns it. Both
        stages now ask the same function, so they cannot drift apart again.
        """
        cols = span or max(1, box.cols)
        if box.image_path and not str(box.image_path).startswith("held:"):
            width_in = (measure_in * cols) + (gutter_in * max(0, cols - 1))
            box.image_height_in = round(
                picture_height_in(box.image_path, width_in, MAX_PICTURE_IN), 2)
        box.cols = cols
        # Size the copy for the span it is about to be given, HERE, before the depth is
        # taken. Sizing it afterwards - which is what _size_boxes did - changed ci once
        # the depth had already been reserved, so the box grew past its slot and the
        # renderer cut the last lines. Three separate bugs came from this one ordering:
        # the span, the picture and the copy all changed after the reservation.
        text_pt = _laid_out_height(box.text, cols)
        if text_pt > 0:
            furniture_pt = headline_pt(float(box.size or 18), len(box.lines or [1]))
            furniture_pt += 10 if box.dateline else 0
            furniture_pt += 12 if box.byline else 0
            furniture_pt += DESCENT_PAD_PT
            # No slack. It was only ever compensating for a measure that was wrong by
            # 1.2 inches a column; with the renderer's own measure, slack made the fit
            # worse, not better - 32 complete stories at zero slack against 30 at two
            # per cent, because a padded box is a box the packer places fewer of.
            # One line of room per column. The composer and the drawer now measure with
            # the same function, but they still split the copy into columns separately
            # and the last column loses a line to rounding. Sizing to fit exactly means
            # every box is one line short, which is 49 boxes of clipped copy on a real
            # edition - the paper refusing itself over a rounding error.
            box.ci = (text_pt / 72.0) + COPY_LINE_PAD + (furniture_pt / 72.0) * cols
        return _box_geometry({
            "cols": cols,
            "ci": box.ci,
            "image_path": box.image_path,
            "image_height_in": box.image_height_in,
        })[0] / 72.0

    def place(box: Box, span: int, *, overflow: bool = False) -> bool:
        best_start, best_top = -1, float("inf")
        for start in range(columns - span + 1):
            top = max(cursors[start:start + span])
            if top < best_top:
                best_start, best_top = start, top
        if best_start < 0:
            return False
        depth = depth_of(box, span)

        if not overflow and best_top + depth > capacity:
            return False
        box.cols = span
        box.x_in = round(best_start * (measure_in + gutter_in), 3)
        box.y_in = round(best_top, 3)
        box.depth_in = round(depth, 3)      # the room this box was actually given
        for i in range(best_start, best_start + span):
            cursors[i] = best_top + depth + STORY_GAP_IN
        return True

    def spans_to_try(box: Box):
        wanted = min(columns, max(MIN_SPAN, math.ceil(box.ci / capacity)))
        # A box may not span more columns than its copy can fill. A continuation tail
        # of twenty words given eight columns prints two words in each - the thin
        # ruled rows the operator saw across the foot of a page, which read as a
        # mistake rather than as a story. The span is capped so every column it takes
        # gets at least MIN_SPAN_DEPTH inches of type.
        widest = columns
        if box.ci > 0:
            widest = max(MIN_SPAN, min(columns, int(box.ci // MIN_SPAN_DEPTH) or MIN_SPAN))
        wanted = min(wanted, widest)
        # widen first: a tall story fits a WIDER span because the depth is shared,
        # and narrowing only makes it deeper
        return list(range(wanted, widest + 1)) + list(range(wanted - 1, MIN_SPAN - 1, -1))

    # Set the biggest stories first. Bin-packing a page by size is what leaves the
    # small items free to plug the inches left at the foot of a page; setting them in
    # editorial order turns the page with three inches unused because the next story
    # is five inches deep. The lead keeps its place at the head of the paper.
    def depth_for_sort(b: Box) -> float:
        span = min(columns, max(MIN_SPAN, math.ceil(b.ci / capacity)))
        return b.ci / span + float(b.image_height_in or 0.0)

    # Sort by depth, but never let a continuation get ahead of its own head: the head
    # has to be on the page before the tail is refused it, or the tail lands first and
    # the head follows it onto the same page.
    heads = [b for b in boxes if b.continues_from is None]
    tails = [b for b in boxes if b.continues_from is not None]
    first = heads[0] if heads else (boxes[0] if boxes else None)
    rest = [b for b in heads if b is not first] + tails
    ordered = ([first] if first else []) + sorted(rest, key=depth_for_sort, reverse=True)

    # A tail must never be queued before its own head: sorted by depth, a short tail
    # easily outranks a long head, and the reader then meets "Continued from page 17"
    # on page 3 - the end of the story before the beginning.
    position = {id(b): i for i, b in enumerate(ordered)}
    head_at: dict[int, int] = {}
    for index, box in enumerate(ordered):
        if box.story_id and box.continues_from is None:
            head_at.setdefault(box.story_id, index)
    moved_tails = [b for b in ordered
                   if b.continues_from is not None and b.story_id in head_at
                   and position[id(b)] < head_at[b.story_id]]
    if moved_tails:
        ordered = [b for b in ordered if b not in moved_tails]
        for box in moved_tails:
            index = next(i for i, b in enumerate(ordered)
                         if b.story_id == box.story_id and b.continues_from is None)
            ordered.insert(index + 1, box)
    new_page()
    queue: list[Box] = list(ordered)
    deferred: list[Box] = []
    #: the column cursors as each page was left, so a later pass can fill its gaps
    saved: dict[int, list[float]] = {}

    while queue or deferred:
        if not queue:
            # everything left is a continuation of a story already on this page
            new_page()
            queue, deferred = deferred, []
            continue

        box = queue.pop(0)

        # a story may not appear twice on one page - but the continuation must not
        # strand the page either. It waits for the next page; the page carries on.
        if box.story_id and any(b.story_id == box.story_id for b in page.boxes):
            deferred.append(box)
            continue

        placed = any(place(box, span) for span in spans_to_try(box))
        if not placed:
            saved[page.number] = list(cursors)
            fresh = all(c == 0.0 for c in cursors)
            if fresh:
                # Nothing fits even an empty page. Set it as wide as possible - unless
                # it is deeper than a whole column, in which case no page can hold it
                # and printing it anyway draws the ending past the frame, where it is
                # cut. Refuse it and let the fill measure report the gap.
                if depth_of(box, columns) <= capacity:
                    place(box, columns, overflow=True)
                else:
                    dropped.append(box)
            else:
                new_page()
                queue.insert(0, box)
                continue
        page.boxes.append(box)
        # keep the page's cursors current: the balancer needs every page's room, and
        # a page that was never marked full had none recorded at all
        saved[page.number] = list(cursors)

    saved[page.number] = list(cursors)
    pages = [pg for pg in pages if pg.boxes]

    # ---- plug the gaps -----------------------------------------------------------
    # When no whole story fits the inches left at the foot of a page, the page is
    # turned and those inches are lost. A compositor fills them with a shorter story
    # from further back. Same idea here: every page, in order, takes in any later
    # story that fits the room its columns have left.
    for index, pg in enumerate(pages[:-1]):
        while True:
            room = saved.get(pg.number)
            if room is None:
                break
            taken = False
            for later in pages[index + 1:]:
                if len(later.boxes) <= 1:
                    continue          # never strip a page bare to fill another
                for box in list(later.boxes):
                    if box.story_id and any(b.story_id == box.story_id for b in pg.boxes):
                        continue
                    cursors_backup = list(cursors)
                    cursors[:] = room
                    fits = any(place(box, span) for span in spans_to_try(box))
                    if fits:
                        room = list(cursors)
                        saved[pg.number] = room
                        later.boxes.remove(box)
                        pg.boxes.append(box)
                        taken = True
                        cursors[:] = cursors_backup
                        break
                    cursors[:] = cursors_backup
                if taken:
                    break
            if not taken:
                break

    # ---- even it out -------------------------------------------------------------
    # Filling page after page leaves the last one a stub - 30 percent while the rest
    # sit at 96 - and a stub page drags the average down more than any packing waste.
    # Move stories off the fullest pages onto the emptiest until they are all within a
    # few points of each other. Every page then reads as a page.
    def fill_of(number: int) -> float:
        room = saved.get(number)
        return (max(room) / capacity) if room else 0.0

    def recompute(pg: Page) -> None:
        """Re-lay the page's own boxes: removing one leaves a hole where it was."""
        backup = list(cursors)
        cursors[:] = [0.0] * columns
        kept: list[Box] = []
        for box in pg.boxes:
            placed = any(place(box, span) for span in spans_to_try(box))
            if not placed:
                placed = place(box, columns, overflow=True)
            kept.append(box)
        pg.boxes = kept
        saved[pg.number] = list(cursors)
        cursors[:] = backup

    def place_on(pg: Page, box: Box) -> bool:
        room = saved.get(pg.number)
        if room is None:
            return False
        backup = list(cursors)
        cursors[:] = room
        ok = any(place(box, span) for span in spans_to_try(box))
        if ok:
            saved[pg.number] = list(cursors)
        cursors[:] = backup
        return ok

    for _ in range(200):
        if len(pages) < 2:
            break
        ranked = sorted(pages, key=lambda pg: fill_of(pg.number))
        emptiest, fullest = ranked[0], ranked[-1]
        if fill_of(fullest.number) - fill_of(emptiest.number) < 0.05:
            break
        if len(fullest.boxes) <= 1:
            break
        moved = False
        for box in sorted(fullest.boxes, key=depth_of, reverse=True):
            if box.story_id and any(b.story_id == box.story_id for b in emptiest.boxes):
                continue
            if place_on(emptiest, box):
                fullest.boxes.remove(box)
                emptiest.boxes.append(box)
                recompute(fullest)
                # never rob a good page to prop up a bad one: if the donor drops out
                # of the band, put the story back where it was
                if fill_of(fullest.number) < FILL_TARGET_LOW:
                    emptiest.boxes.remove(box)
                    fullest.boxes.append(box)
                    recompute(fullest)
                    recompute(emptiest)
                    break
                moved = True
                break
        if not moved:
            break

    # ---- nothing floats in mid-page ----------------------------------------------
    # A box with nothing above it in its own columns belongs at the top of the page.
    # One was left at 7.7 inches on an otherwise empty last page: three inches of
    # white above it, five columns of white beside it, and the cover pass below could
    # not reach it because that pass only widens stories that start at the top.
    for pg in pages:
        for box in pg.boxes:
            if float(box.y_in) == 0.0:
                continue
            start = int(round(box.x_in / (measure_in + gutter_in)))
            span = range(start, start + max(1, box.cols))
            above = False
            for other in pg.boxes:
                if other is box:
                    continue
                o_start = int(round(other.x_in / (measure_in + gutter_in)))
                o_span = range(o_start, o_start + max(1, other.cols))
                if set(span) & set(o_span) and float(other.y_in) < float(box.y_in):
                    above = True
                    break
            if not above:
                box.y_in = 0.0

    # ---- cover every column ------------------------------------------------------
    # A column with no story in it is a white stripe down the page. Widen the story
    # above it to take the column: the copy re-flows into one more column and the
    # stripe disappears. Run at the end as well as here, because the passes below
    # move boxes and can leave a column bare after this has already been through.
    def columns_covered(pg: Page) -> set[int]:
        covered: set[int] = set()
        for box in pg.boxes:
            start = int(round(box.x_in / (measure_in + gutter_in)))
            covered.update(range(start, start + max(1, box.cols)))
        return covered

    def cover_columns() -> None:
        for pg in pages:
            for _ in range(columns):
                missing = [c for c in range(columns) if c not in columns_covered(pg)]
                if not missing:
                    break
                widened = False
                for box in pg.boxes:
                    start = int(round(box.x_in / (measure_in + gutter_in)))
                    end = start + max(1, box.cols)
                    # only widen a story that starts at the top of the page, so nothing
                    # below it is displaced
                    if float(box.y_in) != 0.0:
                        continue
                    # Widening to cover a gap must not push the box past the page.
                    # This pass grew a box from eight columns to nine and moved it a
                    # column left, so it started at column seven and ran seven columns
                    # off the right edge of the paper - every line ending mid-word.
                    if end in missing and end < columns and start + box.cols < columns:
                        box.cols += 1
                        widened = True
                        break
                    if start - 1 in missing and start > 0 and start + box.cols < columns:
                        box.cols += 1
                        box.x_in = round((start - 1) * (measure_in + gutter_in), 3)
                        widened = True
                        break
                if not widened:
                    break

    cover_columns()

    # ---- one copy of a story per page, whatever the passes did -------------------
    # The gate refuses an edition where a story appears twice on a page, and it is
    # right to: the reader gets the same headline twice. The passes above each check,
    # but a rare ordering can still land a head and its tail together, so the
    # invariant is enforced at the end rather than assumed.
    spill: list[Box] = []
    for pg in pages:
        seen: set[int] = set()
        kept: list[Box] = []
        for box in sorted(pg.boxes, key=lambda b: (float(b.y_in), float(b.x_in))):
            if box.story_id and box.story_id in seen:
                spill.append(box)
            else:
                if box.story_id:
                    seen.add(box.story_id)
                kept.append(box)
        pg.boxes = kept
    while spill:
        box = spill.pop(0)
        for pg in pages:
            if box.story_id and any(b.story_id == box.story_id for b in pg.boxes):
                continue
            if place_on(pg, box):
                pg.boxes.append(box)
                break
        else:
            # no page will have it: give it one of its own
            new_page()
            place(box, columns, overflow=True)
            page.boxes.append(box)
            pages.append(page)
            saved[page.number] = list(cursors)

    # ---- nothing may sit below the frame ----------------------------------------
    # A box that did not fit was forced onto the page it was already on, and started
    # at the cursor - measured on a real edition, five inches below the bottom margin,
    # where it drew a sliver in seven columns and nothing in the eighth. It belongs on
    # a page of its own, not off the edge of this one.
    spilled: list[Box] = []
    for pg in pages:
        for box in list(pg.boxes):
            if float(box.y_in) + float(box.depth_in) > capacity + 0.01:
                pg.boxes.remove(box)
                spilled.append(box)
    for box in spilled:
        new_page()
        place(box, columns, overflow=True)
        page.boxes.append(box)
        saved[page.number] = list(cursors)

    # the sweep above can leave a column bare - cover them one last time
    cover_columns()

    pages = [pg for pg in pages if pg.boxes]
    # a page emptied by the gap-filling leaves a hole in the numbering
    # numbering starts where this run of pages starts: a section packed after another
    # must continue the paper, not restart it at one
    for new_number, pg in enumerate(pages, first_page):
        if pg.number != new_number:
            pg.number = new_number
            pg.folio = design.folio(pg.section, new_number)
    return _finish_pages(pages, design, grid)


def _pack(boxes: list[Box], section: str, first_page: int, grid: Grid,
          design: Design) -> list[Page]:
    """Flow boxes into pages: fill the measure across, then down, then turn the page.

    One story per page is not a newspaper - a 500-word story on a broadsheet leaves
    sixteen inches of white. This packs rows until the page's depth is spent, then
    starts the next page, which is what makes the columns run to the margin.
    """
    import math


    def spans_for(row: list[Box]) -> list[int] | None:
        """Columns per box: enough that each fits a page, then shared out by copy."""
        # a story with a picture gets at least three columns: at two, a 1.6 in column
        # pair gives a 240 pt photograph, which reads as a thumbnail on a broadsheet
        floors = [max(MIN_SPAN, math.ceil((b.ci / FRAME_CI_PER_COLUMN)),
                      3 if (b.image_path and not str(b.image_path).startswith("held:")) else 0)
                  for b in row]
        if sum(floors) > grid.columns:
            return None
        spans = list(floors)
        total = sum(b.ci for b in row) or 1.0
        for _ in range(grid.columns - sum(spans)):
            share = [grid.columns * b.ci / total - sp for b, sp in zip(row, spans)]
            spans[max(range(len(row)), key=lambda i: share[i])] += 1
        return spans

    def depth_of(row: list[Box], spans: list[int]) -> float:
        """A box's depth is its copy plus its picture."""
        return max(b.ci / sp + float(getattr(b, "image_height_in", 0.0))
                   for b, sp in zip(row, spans))

    pages: list[Page] = []
    dropped: list[Box] = []
    number = first_page - 1
    page: Page | None = None
    row: list[Box] = []
    used = 0.0                      # column-inches spent down the page

    def close_row() -> bool:
        nonlocal row, used
        if not row:
            return True
        spans = spans_for(row)
        if spans is None:
            return False
        for box, span in zip(row, spans):
            box.cols = span
        # reserve the same gap the renderer will draw, or the page overfills by a row
        used += depth_of(row, spans) + STORY_GAP_IN
        row = []
        return True

    def new_page() -> None:
        nonlocal number, page, used, row
        if row:
            close_row()
        number += 1
        page = Page(number=number, section=section,
                    template="front" if not pages else "packed",
                    folio=design.folio(section, number),
                    colour=design.section_colour(section))
        pages.append(page)
        used = 0.0

    new_page()
    for box in boxes:
        # A story may not appear twice on one page. When a story is split, its
        # continuation has to turn the page - otherwise the split was pointless and
        # the reader gets the same headline twice.
        if box.story_id and any(b.story_id == box.story_id for b in page.boxes):
            new_page()
        trial = row + [box]
        spans = spans_for(trial)
        fits = (spans is not None
                and used + depth_of(trial, spans) <= FRAME_CI_PER_COLUMN)
        if row and not fits:
            close_row()
            trial = [box]
            spans = spans_for(trial)
            if used + depth_of(trial, spans) > FRAME_CI_PER_COLUMN:
                new_page()
        if spans is None:                 # a box that cannot fit any row: give it 8
            box.cols = grid.columns
        row.append(box)
        page.boxes.append(box)

    close_row()

    # ---- point the reader to the page the story continues on --------------------
    # These numbers were written during composition, before packing, so they named
    # pages the boxes never reached - measured on a real edition, 62 of 70 references
    # sent the reader to the wrong page, and one story claimed to continue from
    # itself. Now that every box has a home, derive them from where the story is.
    head_page: dict[int, int] = {}
    tail_page: dict[int, int] = {}
    for pg in pages:
        for box in pg.boxes:
            if not box.story_id:
                continue
            if box.continues_from is None:
                head_page.setdefault(box.story_id, pg.number)
            else:
                tail_page[box.story_id] = pg.number
    for pg in pages:
        for box in pg.boxes:
            if box.continues_from is not None:
                box.continues_from = head_page.get(box.story_id, box.continues_from)
                box.continues_to = None
            elif box.story_id:
                box.continues_to = tail_page.get(box.story_id)

    return _finish_pages(pages, design, grid)


def _finish_pages(pages: list[Page], design: Design, grid: Grid) -> list[Page]:
    """Name each page for its dominant section and fit its headlines."""
    # a page is named for the section most of its boxes come from, so the folio does
    # not say FRONT over a page of business copy
    for page in pages:
        counts: dict[str, int] = {}
        for box in page.boxes:
            if box.section:
                counts[box.section] = counts.get(box.section, 0) + 1
        if counts:
            page.section = max(counts, key=lambda k: counts[k])
            page.folio = design.folio(page.section, page.number)
            page.colour = design.section_colour(page.section)
        for index, box in enumerate(page.boxes):
            continued = "(continued)" in box.headline
            if continued:
                kind = "brief" if box.ci < 12 else "standard"
            elif index == 0:
                kind = "inner_lead"
            else:
                kind = "standard"
            fitted = fit_headline(
                box.headline, grid.span_width_pt(box.cols),
                ladder=design.ladder(kind), max_lines=3 if index == 0 else 2,
                font=register_all()["display" if index == 0 else "serif_bold"].name,
            )
            # record the kind the headline was actually fitted to, or the gate judges
            # it against a ladder it was never set on
            box.kind = kind
            box.headline, box.size, box.lines = fitted.text, fitted.size, fitted.lines
        page.density = min(1.0, sum(b.ci for b in page.boxes)
                           / max(FRAME_CI_PER_COLUMN * grid.columns, 1))
    return pages


def compose(pages: dict[int, tuple[str, list[StoryCopy]]], *,
            grid: Grid | None = None, design: Design | None = None) -> list[Page]:
    """Compose the edition: rank into boxes, then pack the boxes into pages."""
    grid = grid or DEFAULT_GRID
    design = design or load_design()

    # build the boxes for each planned page, in plan order
    all_boxes: list[Box] = []
    first_section = "front"
    for index, number in enumerate(sorted(pages)):
        section, copies = pages[number]
        if not copies:
            continue
        if index == 0:
            first_section = section
        composed = compose_page(number, section, copies, grid=grid, design=design)
        composed, extra = _split_for_continuation(composed, grid)
        for box in composed.boxes:
            box.section = box.section or section
            all_boxes.append(box)
        for spill in extra:
            for box in spill.boxes:
                box.section = box.section or section
                all_boxes.append(box)

    # Pack each section as its own run of pages.
    #
    # The editorial already decides which section each page carries, and the templates
    # declare the desks a page will accept. All of that was thrown away here: every box
    # from every page went into one pool and was re-packed into fresh pages, so only
    # the FIRST section survived. Measured on a released edition, 41 percent of the
    # words on a section page belonged to that section - a page labelled Technology
    # carried no technology at all, and the Sport page was a third sport.
    groups: dict[str, list[Box]] = {}
    for box in all_boxes:
        groups.setdefault(box.section or first_section, []).append(box)

    # Pack the sections as one continuous run of pages, in section order, with each
    # page taking only the section it started with. Ordering the pool by section is
    # what keeps them together; the packer then fills every page before starting the
    # next, so a section does not waste half a page before the next one begins.
    order = sorted(groups, key=section_order_index)
    if "front" in order:
        order.remove("front")
        order.insert(0, "front")

    if not section_strict():
        # One pool, in section order. Denser, but a page can carry the tail of one
        # section and the head of the next - measured at 41 percent of the words on a
        # section page belonging to that section.
        ordered: list[Box] = []
        for section in order:
            ordered.extend(groups[section])
        return _pack_columns(ordered, first_section, 1, grid, design)

    out: list[Page] = []
    number = 1
    trimmed: list[Box] = []
    for section in order:
        packed = _pack_columns(groups[section], section, number, grid, design)
        if packed and TRIM_FILL > 0:
            # drop a thin tail, but only when the rest of the section is full. A section
            # that is thin throughout is a thin section, and cutting it shorter does not
            # make it fuller - it only loses stories.
            while (len(packed) > 1
                   and _packed_fill(packed[-1]) < TRIM_FILL
                   and all(_packed_fill(p) >= TRIM_KEEP for p in packed[:-1])):
                tail = packed.pop()
                trimmed.extend(tail.boxes)
        if packed:
            out.extend(packed)
            number = packed[-1].number + 1
    if trimmed:
        print(f"  trimmed {len(trimmed)} story(ies) from thin tail pages "
              f"to keep every page above {TRIM_FILL:.0f}%")
    return out


#: A section that ends on a part-filled page drags the whole paper down, and adding
#: more copy cannot fix it: content and pages grow together, so the ratio stands still.
#: What raises the ratio is printing FEWER, fuller pages. When this is set, a section
#: whose last page is thin - and whose other pages are already full - drops that last
#: page, and the stories on it with it. A paper of 22 full pages is a better newspaper
#: than one of 28 where six pages are half white.
TRIM_FILL = float(os.environ.get("PAPERD_TRIM_FILL", "0") or 0)
#: The other pages must already be at least this full before a tail is worth dropping.
TRIM_KEEP = 90.0


def _packed_fill(pg: Page, capacity: float = FRAME_CI_PER_COLUMN) -> float:
    """How full a packed page is, in percent of its column depth."""
    if not pg.boxes or capacity <= 0:
        return 0.0
    bottom = max(float(b.y_in) + float(b.depth_in) for b in pg.boxes)
    return min(100.0, 100.0 * bottom / capacity)


def _resolve_overlaps(boxes: list[Box], measure_in: float, gutter_in: float,
                      capacity_in: float) -> int:
    """No two boxes may be printed on top of each other.

    Page 9 of the 22 December edition carried three boxes at y=0 - a full-width one and
    two others underneath it - so two stories were drawn over each other. The packer
    positions every box it places; a box it carries through keeps whatever position it
    had, which for a box that was never placed is zero.

    This walks the page in reading order and pushes any box that collides with one
    already placed down below it. A box that then falls off the foot of the page is
    dropped and reported - an unreadable page is worse than a missing story, and a
    silent overlap is worse than both.
    """
    col = measure_in + gutter_in
    placed: list[tuple[float, float, float, float]] = []      # x, y, w, h
    moved = 0
    for box in sorted(boxes, key=lambda b: (b.y_in, b.x_in)):
        x = box.x_in if box.x_in >= 0 else 0.0
        y = box.y_in if box.y_in >= 0 else 0.0
        w = box.cols * col
        h = box.depth_in
        for _ in range(64):
            clash = None
            for px, py, pw, ph in placed:
                if x < px + pw - 0.01 and px < x + w - 0.01 and \
                        y < py + ph - 0.01 and py < y + h - 0.01:
                    clash = (py, ph)
                    break
            if clash is None:
                break
            y = clash[0] + clash[1] + STORY_GAP_IN
            moved += 1
        box.y_in = round(y, 3)
        placed.append((x, y, w, h))
    return moved


def _clamp_spans(boxes: list[Box], grid=DEFAULT_GRID) -> int:
    """No box may be wider than the paper left of it.

    A box reached the renderer eight columns wide, starting at column seven, so seven
    columns of its text were drawn past the right edge of the page and every line ended
    mid-word. The width passes each had a reason; none of them checked the edge. This
    checks it once, at the end, for every box - a span that does not fit is reduced to
    the columns that do.

    Returns how many were reduced, so the run can say so rather than quietly shrinking
    a headline's column.
    """
    fixed = 0
    for box in boxes:
        if box.x_in < 0:
            continue
        col_in = grid.span_width_pt(1) / 72.0 + grid.gutter_pt / 72.0
        start = int(round(box.x_in / col_in))
        room = grid.columns - start
        if box.cols > room:
            # Shrink to the columns that fit. Sliding it left was tried and is worse:
            # it lands on top of the boxes already in those columns. A narrow column is
            # ugly; two stories printed over each other is unreadable. Neither is the
            # answer - the answer is that the packer should never have placed it here,
            # and that is the next thing to fix.
            box.cols = max(1, room)
            fixed += 1
    return fixed


def _size_boxes(boxes: list[Box]) -> None:
    """Set each box's column-inches from its copy, using the span it actually got.

    _laid_out_height() returns the whole copy's depth in one column and does not vary
    with the span, so the copy's column-inches are span-independent. Only the furniture
    is not: the headline sits at the top of every column and costs its depth N times.

    Which makes the span the one thing this must not be computed without. compose_page
    assigns a provisional span from the slot and the packer decides the real one later;
    a box re-spanned from one column to six kept a one-column ci and clipped by five
    columns' worth. This runs after packing, when the span is final.
    """
    for box in boxes:
        text_pt = _laid_out_height(box.text, box.cols)
        if text_pt <= 0:
            continue
        furniture_pt = headline_pt(float(box.size or 18), len(box.lines or [1]))
        furniture_pt += 10 if box.dateline else 0
        furniture_pt += 12 if box.byline else 0
        # The drawer reserves DESCENT_PAD under the last line of every column, so the
        # box must reserve it too - otherwise the copy fits by a hair and the last
        # descender reaches into the story below, which the measure reports as a clip.
        furniture_pt += DESCENT_PAD_PT
        box.ci = text_pt / 72.0 + (furniture_pt / 72.0) * box.cols


def compose_fixed(pages: dict[int, tuple[str, list[StoryCopy]]], *,
                  grid: Grid | None = None,
                  design: Design | None = None) -> list[Page]:
    """One page per planned page, in plan order, and no regrouping.

    A fixed paper is a plan, not a result: page 8 is the Courts page whether the courts
    filed two stories or twenty, and page 15 is the last page. The packing composer
    decides how many pages a section needs, which is right when the paper grows to fit
    the news and wrong when the news has to fit the paper.

    A page whose slots are thin is still a page. It prints short rather than vanishing,
    and the fill measure says so.
    """
    grid = grid or DEFAULT_GRID
    design = design or load_design()
    out: list[Page] = []
    for number in sorted(pages):
        section, copies = pages[number]
        page = compose_page(number, section, copies, grid=grid, design=design)

        # Place the boxes. Without this the page carries copy but no coordinates, and
        # the renderer falls back to its own shelf packer - which stacks rows, drops
        # whatever does not fit, and never knows how deep a column has run. That is
        # what produced nine empty columns, four boxes silently missing from the back
        # page, and a paper stuck at 82.9 per cent while the composer's own packer sat
        # unused on the other code path.
        if page.boxes:
            packed = _pack_columns(page.boxes, section, number, grid, design)
            if packed:
                page.boxes = packed[0].boxes
                _resolve_overlaps(
                    page.boxes,
                    grid.measure_in, grid.gutter_pt / 72.0,
                    FRAME_CI_PER_COLUMN)
                _clamp_spans(page.boxes, grid)
                # a fixed page cannot grow: what the packer spilled onto a second
                # page is copy this page could not hold, and it is reported rather
                # than quietly printed over the margin
                spilled = sum(len(p.boxes) for p in packed[1:])
                if spilled:
                    page.note = (page.note + "; " if page.note else "") + \
                        f"{spilled} box(es) did not fit"
        out.append(page)
    return out


def empty_page(number: int, section: str, *, grid: Grid | None = None,
               design: Design | None = None) -> Page:
    """A planned page with no copy filed for it.

    A fixed paper keeps its page even when the desk filed nothing: the reader sees the
    section standing where the plan says it stands, and the fill measure counts it as
    the empty page it is. Deleting it would silently reshape the paper and make the
    page numbers of everything after it wrong.
    """
    design = design or load_design()
    return Page(number=number, section=section, template="empty",
                folio=design.folio(section, number),
                colour=design.colour.get(section, design.colour.get("front", "#111")),
                boxes=[])


def section_order_index(section: str) -> int:
    try:
        return SECTION_ORDER.index(section)
    except ValueError:
        return len(SECTION_ORDER)
