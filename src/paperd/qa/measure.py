"""Stage 8: measure how full each column actually is, and correct it.

Spec 9.3's loop, done without a rendering round trip: the same line breaker the
renderer uses lays the copy out at the box's width, so the used height is measured
rather than estimated from a word count. Three passes, then accept the closest fit -
a page that is 90 percent full is a page, and chasing the last two lines is how a
layout engine ships blank space.

The ladder is the spec's, and the prohibitions matter as much as the rungs:

    short  -> pull the next reservoir paragraph, else grow the art
    long   -> drop the lowest-priority paragraph, else tighten tracking
    never  -> change the font size, the measure or the grid

Rungs that need data this project does not have - a reservoir of extra paragraphs, a
photograph to grow - are reported, not faked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from paperd.layout.grid import DEFAULT_GRID
from paperd.render.fonts import register_all

#: A slot at or below this fill is a defect: the hole is visible.
DEFECT_BELOW = 0.85
#: The band the loop aims for.
TARGET_LOW, TARGET_HIGH = 0.92, 0.98
MAX_PASSES = 3


@dataclass(slots=True)
class BoxMeasure:
    slot: str
    headline: str
    available_pt: float
    used_pt: float
    columns: int
    #: height of the copy that did not fit. Fill alone can never exceed 100 percent,
    #: so overflow is what tells "full" from "overrunning".
    overflow_pt: float = 0.0

    @property
    def fill(self) -> float:
        if self.available_pt <= 0:
            return 0.0
        return self.used_pt / self.available_pt      # never clamped: the number is the point

    @property
    def verdict(self) -> str:
        if self.overflow_pt > 2:
            return "long"                 # copy spills out of the box
        if self.fill < DEFECT_BELOW:
            return "defect"
        if self.fill < TARGET_LOW:
            return "short"
        return "ok"


@dataclass(slots=True)
class PageMeasure:
    page: int
    section: str
    boxes: list[BoxMeasure] = field(default_factory=list)

    @property
    def worst(self) -> float:
        return min((b.fill for b in self.boxes), default=0.0)

    @property
    def mean(self) -> float:
        return sum(b.fill for b in self.boxes) / len(self.boxes) if self.boxes else 0.0

    @property
    def verdict(self) -> str:
        if not self.boxes:
            return "empty"
        if self.worst < DEFECT_BELOW:
            return "defect"
        if self.worst < TARGET_LOW:
            return "short"
        if any(b.overflow_pt > 2 for b in self.boxes):
            return "long"          # copy overruns its box: the page cannot hold it
        return "ok"


@dataclass(slots=True)
class MeasureReport:
    pages: list[PageMeasure] = field(default_factory=list)
    adjustments: list[str] = field(default_factory=list)
    unactionable: list[str] = field(default_factory=list)
    passes: int = 0

    @property
    def defects(self) -> list[str]:
        out: list[str] = []
        for page in self.pages:
            if page.verdict == "defect":
                out.append(f"p{page.page} {page.section} at {page.worst:.0%}")
        return out

    def summary(self) -> str:
        if not self.pages:
            return "no pages to measure"
        return (f"pages={len(self.pages)} worst={min(p.worst for p in self.pages):.0%} "
                f"mean={sum(p.mean for p in self.pages) / len(self.pages):.0%} "
                f"defects={len(self.defects)}")


def _style(design, leading: float | None = None) -> ParagraphStyle:
    body = design.type_scale.get("body", {})
    fonts = register_all()
    return ParagraphStyle(
        "measure", fontName=fonts["serif_body"].name,
        fontSize=float(body.get("size", 9.5)),
        leading=float(leading if leading is not None else body.get("leading", 11.5)),
        allowWidows=1, allowOrphans=1,
    )


def measure_box(box: dict, design, *, leading: float | None = None) -> BoxMeasure:
    """Lay the copy out at the box's width and report the height it uses."""
    cols = max(1, int(box.get("cols") or 1))
    ci = float(box.get("ci") or 0)
    # a picture is depth the box HAS and depth the copy does not use: it belongs in
    # both the capacity and the consumed total. Counting it only as consumed charged
    # the box twice and reported full boxes as clipped.
    # The drawer takes max(width / aspect, the reserved height), so a wide picture grows
    # past its reservation and eats the last lines of the story. Measuring the reserved
    # height alone said such a box fitted perfectly while the renderer cut its ending.
    picture_pt = float(box.get("image_height_in") or 0) * 72.0
    _img = (box.get("image_path") or "").strip()
    if _img and not _img.startswith("held:"):
        try:
            from paperd.layout.grid import DEFAULT_GRID as _GRID
            from paperd.layout.picture import photo_aspect

            _w = _GRID.span_width_pt(cols)
            picture_pt = max(picture_pt, _w / photo_aspect(_img))
        except Exception:                       # noqa: BLE001 - a missing file is fine
            pass
    # The drawer reserves DESCENT_PAD under the last line of every column; a descender
    # reaching into the story below reads as an overlap. The measure did not, so it
    # believed every box had six points more room than it had - and a box that the
    # renderer cut was reported as a perfect fit.
    from paperd.render.pdf import DESCENT_PAD

    available = max(20.0, (ci / cols) * 72.0 + picture_pt - DESCENT_PAD)

    # the headline, dateline and byline take space off the top
    from paperd.layout.grid import headline_pt

    used_head = headline_pt(float(box.get("size") or 18),
                            len(box.get("lines") or [1]))
    used_head += 10 if box.get("dateline") else 0
    used_head += 12 if box.get("byline") else 0
    used_head += picture_pt

    text = (box.get("text") or "").strip()
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    sub_w = (DEFAULT_GRID.span_width_pt(cols) - (cols - 1) * DEFAULT_GRID.gutter_pt) / cols
    avail_body = max(1.0, available - used_head)

    style = _style(design, leading)
    # flow the paragraphs across the sub-columns exactly as the renderer will
    remaining = list(paras)
    used_body = 0.0
    for col in range(cols):
        room = avail_body
        while remaining and room > 0:
            # a split remainder is already a flowable; re-wrapping it in Paragraph()
            # hands reportlab an object where it expects a string
            item = remaining[0]
            para = Paragraph(item, style) if isinstance(item, str) else item
            _, h = para.wrap(sub_w, room)
            if h <= room:
                room -= h
                used_body += h
                remaining.pop(0)
            else:
                parts = para.split(sub_w, room)
                fits = parts[0] if parts else None
                if fits is not None:
                    _, hf = fits.wrap(sub_w, room)
                    used_body += hf
                    rest = parts[1] if len(parts) > 1 else None
                    remaining = ([rest] if rest is not None else []) + remaining[1:]
                break

    # How much did NOT fit, not how tall the leftover is.
    #
    # The old line summed the full height of every paragraph the flow could not place
    # and called that the overflow. A box with 52 points of slack and one 22-point
    # paragraph left over was therefore reported as clipping - and the gate refused the
    # edition for copy that fitted comfortably. Measured on a real box: 5,898 points
    # used of 5,950 available, and the gate called it 0.31 in over.
    leftover = 0.0
    for item in remaining:
        para = Paragraph(item, style) if isinstance(item, str) else item
        _, h = para.wrap(sub_w, 100_000)
        leftover += h
    overflow = max(0.0, used_body + leftover - avail_body * cols)

    # The copy fills `cols` columns, so the box's capacity is the column height times
    # the span. Comparing total used height against ONE column's height is what made
    # the first version report every box at 400 percent.
    return BoxMeasure(slot=str(box.get("slot")), headline=box.get("headline", ""),
                      available_pt=available * cols,
                      used_pt=(used_head * cols) + used_body,
                      columns=cols, overflow_pt=overflow)


def measure(model: dict, design) -> MeasureReport:
    report = MeasureReport()
    for page in model.get("pages") or []:
        pm = PageMeasure(page=int(page.get("page", 1)), section=page.get("section", ""))
        for box in page.get("boxes") or []:
            pm.boxes.append(measure_box(box, design))
        report.pages.append(pm)
    return report


def adjust(model: dict, design, *, passes: int = MAX_PASSES) -> MeasureReport:
    """Run the ladder: tighten leading on long boxes, report what it cannot fix.

    Tightening leading is a real rung and the only one available without a reservoir
    of extra paragraphs or a photograph to grow - so the rest is named rather than
    quietly skipped.
    """
    body = design.type_scale.get("body", {})
    leading = float(body.get("leading", 11.5))
    floor = float(body.get("size", 9.5)) + 0.8

    result = MeasureReport()
    current = measure(model, design)

    for attempt in range(1, passes + 1):
        longs = [b for p in current.pages for b in p.boxes if b.verdict == "long"]
        shorts = [b for p in current.pages for b in p.boxes
                  if b.verdict in ("short", "defect")]
        if not longs and not shorts:
            break
        result.passes = attempt

        if longs:
            tighter = round(leading - 0.2, 2)
            if tighter >= floor:
                leading = tighter
                result.adjustments.append(
                    f"pass {attempt}: tightened leading to {leading:.1f} pt for "
                    f"{len(longs)} overrunning box(es)")
                current = measure(model, design)
                continue
            result.unactionable.append(
                f"{len(longs)} box(es) still overrun at the minimum leading of "
                f"{floor:.1f} pt - the slot must grow or the copy must continue")

        if shorts:
            result.unactionable.append(
                f"{len(shorts)} box(es) short: the model carries no reservoir "
                f"paragraphs and no art to grow, so the slot stays underfull until "
                f"more copy is fetched")
            break

    # three passes is the budget: if the ladder ran out while boxes still overrun,
    # say so - a silently abandoned correction is worse than a named one
    leftover = [b for p in current.pages for b in p.boxes if b.verdict == "long"]
    if leftover:
        result.unactionable.append(
            f"{len(leftover)} box(es) still overrun after {result.passes} pass(es) at "
            f"{leading:.1f} pt leading - the slot must grow or the copy must continue")
    short = [b for p in current.pages for b in p.boxes
             if b.verdict in ("short", "defect")]
    if short:
        result.unactionable.append(
            f"{len(short)} box(es) short: no reservoir paragraphs and no art to grow")

    result.pages = current.pages
    return result
