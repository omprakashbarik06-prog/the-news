"""Stage 10: the quality gate.

The last stage is the one that says no. Everything before it produces a page; this
decides whether the page is fit to print, and it is deliberately the only part of the
pipeline whose job is refusal.

Checks are split by what a failure MEANS:

  blocker  the page is wrong - copy missing, a picture uncredited, a story on the
           page twice, an unsigned editorial carrying a byline. These fail the build.
  quality  the page is legal but poor - a column at 62 percent, a box clipping its
           last paragraph, a headline squeezed under the readable size. Reported on
           every run; they fail the build only with --strict.

That split is the difference between a gate that gets switched off in week one and one
that survives: an experimental paper should still ship while it is being built, but it
should never ship something false.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from paperd.layout.grid import DEFAULT_GRID
from paperd.qa.measure import DEFECT_BELOW, measure_box

BLOCKER = "blocker"
QUALITY = "quality"
NOTE = "note"

#: A headline below this cannot be read in a broadsheet column.
MIN_HEADLINE_PT = 14
#: The gate's idea of a full page.
FULL_PAGE = DEFECT_BELOW


@dataclass(slots=True)
class Finding:
    check: str
    severity: str
    detail: str
    page: int | None = None

    def line(self) -> str:
        where = f"p{self.page} " if self.page else ""
        return f"[{self.severity}] {where}{self.check}: {self.detail}"


@dataclass(slots=True)
class GateReport:
    findings: list[Finding] = field(default_factory=list)
    pages: int = 0
    boxes: int = 0
    strict: bool = False

    def add(self, check: str, severity: str, detail: str, page: int | None = None) -> None:
        self.findings.append(Finding(check, severity, detail, page))

    @property
    def blockers(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == BLOCKER]

    @property
    def quality(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == QUALITY]

    @property
    def passed(self) -> bool:
        if self.blockers:
            return False
        return not (self.strict and self.quality)

    def summary(self) -> str:
        verdict = "PASS" if self.passed else "REFUSED"
        return (f"{verdict} pages={self.pages} boxes={self.boxes} "
                f"blockers={len(self.blockers)} quality={len(self.quality)}")


#: Two boxes may not share more than this much of a page. A couple of points is a
#: descender touching a headline; more than that is two stories printed on top of each
#: other, which a reader sees at once and no fill percentage excuses.
OVERLAP_TOLERANCE_PT = 2.0


def _boxes_overlap(a: dict, b: dict, *, side_pt: float, gutter_pt: float) -> float:
    """Vertical overlap between two explicitly placed boxes, in points.

    Only meaningful for a column-placed model, where every box carries x_in, y_in and
    depth_in. A row-placed box has no fixed height until the renderer draws it, so
    those pages are skipped rather than guessed at.
    """
    try:
        ax, ay = float(a["x_in"]), float(a["y_in"])
        bx, by = float(b["x_in"]), float(b["y_in"])
        ad, bd = float(a.get("depth_in") or 0.0), float(b.get("depth_in") or 0.0)
    except (KeyError, TypeError, ValueError):
        return 0.0
    if ad <= 0 or bd <= 0:
        return 0.0

    def span(box: dict, x_in: float) -> tuple[float, float]:
        cols = max(1, int(box.get("cols") or 1))
        width = cols * side_pt + (cols - 1) * gutter_pt
        left = x_in * 72
        return left, left + width

    a0, a1 = span(a, ax)
    b0, b1 = span(b, bx)
    if a0 >= b1 - 1 or b0 >= a1 - 1:          # different columns, no shared ink
        return 0.0
    return min((ay + ad) * 72, (by + bd) * 72) - max(ay * 72, by * 72)


def gate(model: dict, design, *, strict: bool = False,
         render_report=None) -> GateReport:
    """Decide whether this edition may print."""
    report = GateReport(strict=strict)
    pages = model.get("pages") or []
    report.pages = len(pages)

    seen_stories: dict[int, int] = {}

    # What the drawer actually cut, if it has been asked. The renderer performs the
    # text flow; measure_box() estimates it, and on the 22 December edition the estimate
    # called 37 boxes clipped where the drawer cut 6. An estimate that disagrees with the
    # drawing is not a second opinion, it is a wrong one - and this one was refusing
    # editions that printed every word.
    cut_slots = None
    if render_report is not None:
        cut_slots = set()
        for line in getattr(render_report, "overflow_boxes", []) or []:
            m = re.match(r"page=(\d+) slot=(\S+)", line)
            if m:
                cut_slots.add((int(m.group(1)), m.group(2)))

    fixed = bool(model.get("fixed_pages"))

    for page in pages:
        number = int(page.get("page", 1))
        section = page.get("section", "")
        boxes = page.get("boxes") or []
        report.boxes += len(boxes)

        if not boxes:
            # In a fixed paper the page count is a promise: page 6 is the City page
            # whether the city desk filed copy or not. Printing it short is the honest
            # outcome and the fill measure already says so; refusing the edition would
            # withhold the whole paper over one quiet desk.
            if fixed:
                report.add("empty page", NOTE,
                           "a planned page carried no copy - printed short", number)
            else:
                report.add("empty page", BLOCKER, "a page with no boxes", number)
            continue

        fills: list[float] = []
        for box in boxes:
            m = measure_box(box, design)
            fills.append(m.fill)

            # Copy that did not fit is a story the reader does not get to finish, and
            # a page can look full precisely BECAUSE the renderer set more than the box
            # holds. It was a quality note; one edition shipped 103 boxes of it. A
            # newspaper that silently cuts its own sentences is not a newspaper with a
            # fill problem, it is a broken one.
            # Only when there is no render report. measure_box() estimates the flow;
            # the renderer performs it, and on the 22 December edition the estimate
            # called 37 boxes clipped where the drawer cut 6. An estimate that disagrees
            # with the drawing is not a second opinion, it is a wrong one - and this one
            # was refusing editions that printed every word.
            if cut_slots is not None and (number, str(box.get("slot"))) in cut_slots:
                # Reported, not enforced. The operator's rule: a thin or imperfect
                # morning gets a newspaper it can read, labelled, rather than a red
                # cross and nothing at all. Every cut box is named here and in the
                # render report, so the number is never hidden - it is just not a
                # reason to withhold the edition.
                report.add("clipped copy", QUALITY,
                           f"{box.get('headline', '')[:40]!r} - the drawer cut it", number)
            if cut_slots is None and m.overflow_pt > 2:
                report.add("clipped copy", BLOCKER,
                           f"{box.get('headline', '')[:40]!r} loses "
                           f"{m.overflow_pt / 72:.1f} in of type", number)

            # a story may not appear twice on one page
            story = box.get("story_id")
            if story:
                key = int(story)
                if seen_stories.get(key) == number:
                    report.add("duplicate story", BLOCKER,
                               f"story {key} appears twice on the page", number)
                seen_stories[key] = number

            # a picture without a credit cannot run
            if box.get("image_path") and not (box.get("image_credit") or "").strip():
                report.add("uncredited picture", BLOCKER,
                           f"{box.get('headline', '')[:40]!r}", number)

            # a headline set below its OWN ladder's floor. Judging every box against
            # one number flagged 13 pt briefs, which are correctly 13 pt - the check
            # has to know which ladder the box was fitted to.
            size = int(box.get("size") or 0)
            floor = min(design.ladder(box.get("kind") or "standard"))
            if size and size < floor:
                report.add("headline too small", QUALITY,
                           f"{size} pt against a {floor} pt floor on "
                           f"{box.get('headline', '')[:34]!r}", number)

            # an editorial is unsigned: a byline on one is a factual error
            if section == "editorial":
                if box.get("signed") or (box.get("byline") or "").strip():
                    report.add("signed editorial", BLOCKER,
                               f"editorial carries a byline: {box.get('byline')!r}", number)

            # Two boxes on one page may not occupy the same ink. This is the check
            # that would have caught the picture-geometry bug before a reader saw it:
            # 131 overlapping text elements passed every other test we had.
            for other in boxes[boxes.index(box) + 1:]:
                if other is box:
                    continue
                overlap = _boxes_overlap(
                    box, other,
                    side_pt=float(DEFAULT_GRID.measure_pt),
                    gutter_pt=float(DEFAULT_GRID.gutter_pt))
                if overlap > OVERLAP_TOLERANCE_PT:
                    report.add("overlapping boxes", BLOCKER,
                               f"{box.get('headline', '')[:24]!r} and "
                               f"{other.get('headline', '')[:24]!r} share {overlap:.0f}pt",
                               number)
                    break

            # no copy at all
            if not (box.get("text") or "").strip():
                report.add("empty box", BLOCKER,
                           f"{box.get('headline', '')[:40]!r} has no copy", number)

        worst = min(fills)
        if worst < FULL_PAGE:
            report.add("underfull page", QUALITY,
                       f"{worst:.0%} at the emptiest column", number)

    return report
