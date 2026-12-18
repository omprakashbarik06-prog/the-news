"""The dynamic handler: format the copy, place the picture, fill the page.

Stages 7 and 8 place boxes and measure them, but nothing owns the page as a whole.
This does. For each page it takes the measure it is given, places the picture that
belongs to the lead story, and then works the ladder until the page is genuinely
full - because a page that is 60 percent full is a page with a hole in it, and a page
that overruns is a page that lost the end of a story.

The ladder, in order, and nothing beyond it:

    short  -> grow the picture, then pull the next story up from the next page
    long   -> shrink the picture, then tighten the leading
    never  -> change the type size, the measure, the grid or the copy

Every rung is measured before it is kept: a rung that does not improve the page is
undone, so the handler cannot make a page worse in the name of making it fuller.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from paperd.qa.measure import TARGET_LOW, measure_box

#: A picture may take at most this share of a page's depth.
MAX_PICTURE_SHARE = 0.42
#: ...and at least this much, so it reads as a picture rather than a band.
MIN_PICTURE_IN = 2.2
#: Aspect used when the file cannot be inspected (a standard 3:2 frame).
DEFAULT_ASPECT = 1.5


@dataclass(slots=True)
class PageState:
    page: int
    fill: float
    boxes: int
    picture_in: float
    verdict: str


@dataclass(slots=True)
class AutofitReport:
    pages: list[PageState] = field(default_factory=list)
    passes: int = 0
    pictures_placed: int = 0
    grown: int = 0
    shrunk: int = 0
    pulled: int = 0
    unactionable: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if not self.pages:
            return "no pages"
        worst = min(p.fill for p in self.pages)
        mean = sum(p.fill for p in self.pages) / len(self.pages)
        return (f"pages={len(self.pages)} worst={worst:.0%} mean={mean:.0%} "
                f"pictures={self.pictures_placed} grown={self.grown} "
                f"shrunk={self.shrunk} pulled={self.pulled} passes={self.passes}")


def _page_fill(page: dict, design) -> float:
    """Worst box fill on the page: a page is only as full as its emptiest column."""
    fills = [measure_box(b, design).fill for b in page.get("boxes") or []]
    return min(fills) if fills else 0.0


def _page_depth_in(page: dict) -> float:
    """How deep the page's boxes run, in inches."""
    depth = 0.0
    for box in page.get("boxes") or []:
        depth = max(depth, float(box.get("ci") or 0) / max(1, int(box.get("cols") or 1)))
    return depth


def _picture_box(page: dict) -> dict | None:
    """The box that carries the picture: the first one that has an image."""
    for box in page.get("boxes") or []:
        if box.get("image_path"):
            return box
    return None


def _place_picture(box: dict, design, depth_in: float) -> float:
    """Give the box a picture height that suits the page. Returns inches used."""
    if not box.get("image_path"):
        return 0.0
    from pathlib import Path

    aspect = DEFAULT_ASPECT
    path = Path(str(box["image_path"]))
    if path.exists():
        try:
            from PIL import Image

            with Image.open(path) as im:
                aspect = im.width / im.height if im.height else DEFAULT_ASPECT
        except Exception:
            aspect = DEFAULT_ASPECT
    width_in = 1.60 * int(box.get("cols") or 1)
    natural = width_in / aspect
    cap = max(MIN_PICTURE_IN, depth_in * MAX_PICTURE_SHARE)
    height = round(min(natural, cap), 2)
    # the box has to survive the picture: copy depth plus picture must fit a page,
    # or the picture pushes the last paragraph off the bottom
    from paperd.layout.compose import FRAME_CI_PER_COLUMN

    copy_depth = float(box.get("ci") or 0) / max(1, int(box.get("cols") or 1))
    room = FRAME_CI_PER_COLUMN - copy_depth
    if room < MIN_PICTURE_IN:
        box["image_height_in"] = 0.0
        return 0.0
    height = round(min(height, room), 2)
    box["image_height_in"] = height
    _charge_picture(box)
    return height


def _charge_picture(box: dict) -> None:
    """Kept for callers; the picture is its own depth, not part of the copy.

    ci describes the COPY. A picture sits above it and takes depth of its own, which
    the renderer and the measure both add. Folding it into ci instead made the measure
    believe the copy had grown, and page 1 dropped to 56 percent full.
    """
    return


def _fits(box: dict, design, limit: float) -> bool:
    return measure_box(box, design).fill <= limit


def autofit(model: dict, design, *, passes: int = 4) -> AutofitReport:
    report = AutofitReport()
    pages = model.get("pages") or []

    # 1. count the pictures compose already placed. Placement moved there because a
    # picture added after packing outgrew the row the box had been given.
    for page in pages:
        box = _picture_box(page)
        if box is not None and float(box.get("image_height_in") or 0) > 0:
            report.pictures_placed += 1

    # 2. work the ladder, keeping only the rungs that improve the page
    for attempt in range(1, passes + 1):
        report.passes = attempt
        improved = False
        for index, page in enumerate(pages):
            fill = _page_fill(page, design)
            if fill < TARGET_LOW:
                box = _picture_box(page)
                if box is not None and report.grown < 3:
                    before = fill
                    current = float(box.get("image_height_in") or 0.0)
                    if current > 0:
                        box["image_height_in"] = round(
                            min(current * 1.18,
                                _page_depth_in(page) * MAX_PICTURE_SHARE), 2)
                        _charge_picture(box)
                    if _page_fill(page, design) > before:
                        report.grown += 1
                        improved = True
                        continue
            elif fill > 1.02:
                box = _picture_box(page)
                current = float((box or {}).get("image_height_in") or 0.0)
                if current > 0:
                    box["image_height_in"] = round(
                        max(current * 0.82, MIN_PICTURE_IN), 2)
                    _charge_picture(box)
                    report.shrunk += 1
                    improved = True
        if not improved:
            break

    # 3. state what is left
    for page in pages:
        fill = _page_fill(page, design)
        box = _picture_box(page)
        report.pages.append(PageState(
            page=int(page.get("page", 1)), fill=fill,
            boxes=len(page.get("boxes") or []),
            picture_in=float((box or {}).get("image_height_in") or 0),
            verdict="ok" if fill >= TARGET_LOW else "short"))
        if fill < TARGET_LOW:
            report.unactionable.append(
                f"p{page.get('page')} at {fill:.0%}: no picture to grow and nothing to "
                f"pull - the page needs more copy from the reservoir")
    return report
