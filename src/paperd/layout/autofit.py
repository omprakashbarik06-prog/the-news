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

from paperd.layout.compose import FRAME_CI_PER_COLUMN
import math
from dataclasses import dataclass, field

from paperd.qa.measure import TARGET_LOW, measure_box

#: The band a page is expected to land in once it is filled.
FILL_TARGET_LOW = 0.95
FILL_TARGET_HIGH = 0.985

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


def _carries_story(page: dict, box: dict) -> bool:
    """True if the page already has this story.

    A story may not appear twice on a page - the reader gets the same headline twice
    and the gate refuses the edition. Every pass that moves a box between pages has to
    ask this, and autofit did not: it runs after compose, so it quietly put back the
    duplicate compose had just removed.
    """
    story = box.get("story_id")
    if not story:
        return False
    return any(other.get("story_id") == story for other in (page.get("boxes") or []))


def finalise_pages(pages: list[dict], design, *, fixed: bool = False) -> dict:
    """The last thing done to the model, whatever moved boxes before it.

    Two invariants belong here rather than in each pass, because autofit runs AFTER
    compose and can undo what compose enforced:

      one copy of a story per page - the gate refuses an edition otherwise, and the
        reader gets the same headline twice;
      the continuation signposts point at the right pages - compose derives them from
        where the boxes landed, and any later move makes them stale.
    """
    stats = {"moved": 0, "renumbered": 0}

    # 1. one copy of a story per page
    spill: list[dict] = []
    for page in pages:
        seen: set[int] = set()
        keep: list[dict] = []
        for box in sorted(page.get("boxes") or [],
                          key=lambda b: (float(b.get("y_in", 0)), float(b.get("x_in", 0)))):
            story = box.get("story_id")
            if story and story in seen:
                spill.append(box)
            else:
                if story:
                    seen.add(story)
                keep.append(box)
        page["boxes"] = keep

    for box in spill:
        for page in pages:
            if not _carries_story(page, box):
                page["boxes"].append(box)
                stats["moved"] += 1
                break
        else:
            # no page will have it: give it one of its own rather than drop the story
            template = pages[-1] if pages else {}
            pages.append({
                "page": len(pages) + 1,
                "section": box.get("section") or template.get("section") or "front",
                "folio": "", "colour": template.get("colour") or "#111111",
                "template": "packed", "boxes": [box],
            })
            stats["moved"] += 1

    # 2. re-derive the signposts from where the boxes actually are.
    #    A long read can split into more than one continuation, so the head points at
    #    the FIRST piece and each later piece points at the one before it. Pointing the
    #    head at the last piece sent the reader past the middle of their own story.
    heads: dict[int, int] = {}
    pieces: dict[int, list[tuple[int, dict]]] = {}
    for page in pages:
        number = int(page.get("page", 1))
        for box in page.get("boxes") or []:
            story = box.get("story_id")
            if not story:
                continue
            if box.get("continues_from") is None:
                heads.setdefault(int(story), number)
            else:
                pieces.setdefault(int(story), []).append((number, box))

    for story, chunks in pieces.items():
        chunks.sort(key=lambda pair: pair[0])
        previous = heads.get(story)
        for number, box in chunks:
            # a pointer that sends the reader backwards is worse than none
            box["continues_from"] = previous if previous is not None and previous < number else None
            box["continues_to"] = None
            previous = number

    for page in pages:
        number = int(page.get("page", 1))
        for box in page.get("boxes") or []:
            story = box.get("story_id")
            if not story or box.get("continues_from") is not None:
                continue
            chunks = pieces.get(int(story)) or []
            ahead = [n for n, _ in chunks if n > number]
            box["continues_to"] = min(ahead) if ahead else None

    # 3. a page with nothing on it is a blank sheet in the middle of the paper - but
    # only when the paper is free to reshape itself. A FIXED paper is a plan: page 8
    # is the Courts page whether the courts filed copy or not, and deleting it would
    # renumber everything after it and print a 10-page paper where 15 were promised.
    if not fixed:
        kept = [pg for pg in pages if pg.get("boxes")]
        if len(kept) != len(pages):
            stats["renumbered"] = len(pages) - len(kept)
            for number, page in enumerate(kept, 1):
                page["page"] = number
                page["folio"] = design.folio(page.get("section") or "front", number)
            pages[:] = kept

    return stats


def _page_fill(page: dict, design) -> float:
    """How far down the page its columns run, as a share of the frame.

    This used to return the worst BOX fill on the page, which is a different question
    and a misleading one. A page with a lead running to the foot and a short brief in
    one column is a full page with an empty gap; the old measure called it the brief's
    fill, and autofit then pulled stories from the next page to raise a number that
    adding stories could not move - the brief stayed short whatever arrived.

    A page is full when its columns reach the foot. So: for each of the eight columns,
    find the deepest box covering it, and report the deepest column against the frame.
    """
    boxes = page.get("boxes") or []
    if not boxes:
        return 0.0
    grid = int(design.get("columns") or 8) if isinstance(design, dict) else 8
    frame = float(FRAME_CI_PER_COLUMN)
    depths = [0.0] * grid
    for box in boxes:
        cols = max(1, int(box.get("cols") or 1))
        x_in = float(box.get("x_in", -1))
        # an unplaced box has no column yet; fall back to its own depth
        first = int(round(x_in / _COLUMN_PITCH_IN)) if x_in >= 0 else 0
        depth = float(box.get("ci") or 0) / cols
        for c in range(first, min(grid, first + cols)):
            depths[c] = max(depths[c], depth)
    return min(max(depths) / frame, 1.0) if frame else 0.0


#: Column width plus gutter, in inches - the pitch between column left edges.
_COLUMN_PITCH_IN = 1.60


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

    # 2. work the ladder. The picture heights are the composer's: this handler used to
    # grow and shrink them, and its cap - 42 percent of a shallow page's depth - shrank
    # every photograph to 1.07 in, which is the 77 pt band the operator saw. Placement
    # is a layout decision and belongs where the spans are decided.
    for attempt in range(1, passes + 1):
        report.passes = attempt
        improved = False
        for index, page in enumerate(pages):
            fill = _page_fill(page, design)
            if fill < TARGET_LOW:
                box = _picture_box(page)
                # a picture with no height at all can still be given one
                if box is not None and not float(box.get("image_height_in") or 0):
                    box["image_height_in"] = MIN_PICTURE_IN
                    improved = True
            elif fill > 1.02:
                report.unactionable.append(
                    f"p{page.get('page')} at {fill:.0%}: over full, the composer must "
                    f"give this page fewer columns")
        if not improved:
            break

    # 3. Fill the page from the one after it. A page two-thirds full is a page with a
    #    hole, and the hole is nearly always fillable with the next story, which is
    #    already written, already measured and already sitting on the next page.
    # A column-placed page carries an explicit x and y for every box. Moving a box to
    # another page would leave those coordinates pointing at where it used to be - it
    # drew in the wrong place and punched holes in both pages, which is how a 95.8
    # percent edition fell to 90.5 with nine empty columns. The column packer already
    # fills and balances its own pages, so these two row-model passes stand down.
    column_placed = any(float(b.get("x_in", -1)) >= 0
                        for page in pages for b in (page.get("boxes") or []))

    for _ in range(passes if not column_placed else 0):
        moved = 0
        for index in range(len(pages) - 1):
            page, nxt = pages[index], pages[index + 1]
            if not nxt.get("boxes"):
                continue
            fill = _page_fill(page, design)
            if fill >= FILL_TARGET_LOW:
                continue
            # never strip the next page bare: a page with one story is a page, an
            # empty page is a blank sheet in the middle of the paper
            if len(nxt["boxes"]) <= 1:
                continue
            candidate = nxt["boxes"][0]
            if _carries_story(page, candidate):
                continue          # its head is already here
            page["boxes"].append(candidate)
            if _page_fill(page, design) > FILL_TARGET_HIGH:
                page["boxes"].pop()          # it would overfill: leave it
            else:
                nxt["boxes"].pop(0)
                moved += 1
        report.pulled += moved
        if not moved:
            break

    # 4. A short final page cannot be filled from a page after it - there is none. Its
    #    stories go back into the pages before, which almost always have room, and the
    #    empty page is dropped rather than printed as a near-blank sheet.
    while len(pages) > 1 and not column_placed:
        last = pages[-1]
        if not last.get("boxes") or _page_fill(last, design) >= 0.60:
            break
        homeless = list(last["boxes"])
        placed = 0
        for box in homeless:
            for page in reversed(pages[:-1]):
                if _carries_story(page, box):
                    continue      # would print the same story twice
                page["boxes"].append(box)
                if _page_fill(page, design) <= FILL_TARGET_HIGH:
                    placed += 1
                    break
                page["boxes"].pop()
        if placed == len(homeless):
            pages.pop()
            report.pulled += placed
        else:
            # put back whatever did not fit and stop trying
            for box in homeless[placed:]:
                last["boxes"].append(box)
            break

    # 5. state what is left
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

    # the model is finished: nothing may touch it after this
    stats = finalise_pages(pages, design, fixed=bool(model.get("fixed_pages")))
    if stats["moved"]:
        report.pulled += stats["moved"]
        report.unactionable.append(
            f"{stats['moved']} duplicate story copy(ies) moved to another page")
    return report
