"""A page should read like a page: a mix of lengths, and a signpost to the rest."""

from __future__ import annotations

import pymupdf

from paperd.editorial.allocate import LENGTH_ORDER, length_class
from paperd.layout.compose import Box, compose


def test_the_length_bands_cover_every_story():
    assert length_class(1200) == "high"
    assert length_class(500) == "medium"
    assert length_class(200) == "low"
    assert length_class(40) == "very_low"
    # a story of exactly zero words is still a story, not an error
    assert length_class(0) == "very_low"


def test_a_page_carries_more_than_one_length_band():
    """The allocator asks for a band the page does not have yet."""
    page_classes = {"high"}
    missing = [c for c in LENGTH_ORDER if c not in page_classes]
    assert missing[0] == "medium", "after a long read the page wants a medium report"


def _box(n: int, ci: float, words: int, span: int = 4) -> Box:
    return Box(story_id=n, slot=f"s{n}", shape="standard", cols=span, rows_in=0.0,
               ci=ci, kind="standard", headline=f"Story {n}", size=18,
               lines=[f"Story {n}"], words=words, text="\n\n".join(["word " * 60] * 3))


def test_the_reader_is_told_which_page_to_turn_to(tmp_path):
    """A story split across pages must signpost it, both ways.

    The page numbers are derived AFTER packing now, because the ones written during
    composition could name a page the box never reached.
    """
    from paperd.render.pdf import render

    body = "\n\n".join(" ".join(["word"] * 40) for _ in range(3))

    def story(n: int, head: str, **extra) -> dict:
        return {"story_id": n, "slot": f"s{n}", "cols": 8, "ci": 10.0,
                "kind": "standard", "headline": head, "size": 21, "lines": [head],
                "devices": [], "words": 120, "text": body, **extra}

    model = {"pages": [
        {"page": 1, "section": "front", "folio": "F \u00b7 1", "colour": "#111",
         "boxes": [story(1, "The long read", continues_to=2)]},
        {"page": 2, "section": "front", "folio": "F \u00b7 2", "colour": "#111",
         "boxes": [story(1, "The long read (continued)", continues_from=1)]},
    ]}
    out = tmp_path / "cont.pdf"
    render(model, out)

    with pymupdf.open(out) as doc:
        first = doc[0].get_text()
        second = doc[1].get_text()
    assert "Continued on page 2" in first, first[:200]
    assert "Continued from page 1" in second, second[:200]


def test_continuation_pages_are_derived_from_where_the_story_landed():
    """The signpost must name the page the other half is really on.

    These numbers used to be written during composition, before packing. Measured on a
    real edition, 62 of 70 references sent the reader to the wrong page and one story
    claimed to continue from itself. They are derived after packing now.
    """
    from paperd.layout.compose import _pack
    from paperd.layout.design import load_design
    from paperd.layout.grid import DEFAULT_GRID

    design = load_design()

    def box(n: int, ci: float, *, from_page: int | None = None) -> Box:
        return Box(story_id=1, slot=f"s{n}", shape="standard", cols=4, rows_in=0.0,
                   ci=ci, kind="standard", headline=f"Part {n}", size=18,
                   lines=[f"Part {n}"], words=200, text="Copy.",
                   continues_from=from_page,
                   continues_to=99 if from_page is None else None)

    # a head, then enough other copy to push its continuation well past page one
    boxes = [box(0, 30.0)] + [box(n, 26.0) for n in range(1, 4)]
    boxes.append(box(9, 30.0, from_page=99))     # a deliberately wrong signpost
    boxes += [box(n, 26.0) for n in range(10, 16)]

    pages = _pack(boxes, "front", 1, DEFAULT_GRID, design)
    where: dict[tuple[int, str], int] = {}
    for page in pages:
        for b in page.boxes:
            kind = "head" if b.continues_from is None else "tail"
            where.setdefault((b.story_id, kind), page.number)

    for page in pages:
        for b in page.boxes:
            if b.continues_from is not None:
                assert b.continues_from == where[(b.story_id, "head")], (
                    f"page {page.number} says it came from page {b.continues_from}, "
                    f"but the story started on page {where[(b.story_id, 'head')]}")
            elif b.continues_to is not None:
                assert b.continues_to == where[(b.story_id, "tail")], (
                    f"page {page.number} says it runs to page {b.continues_to}, "
                    f"but the rest is on page {where[(b.story_id, 'tail')]}")


def test_no_page_carries_a_story_twice():
    """The gate refuses an edition where a story appears twice on a page.

    It is right to: the reader gets the same headline twice. The column packer's
    passes each check, but a rare ordering can still land a head and its tail
    together, so the invariant is enforced at the end and tested here.
    """
    from paperd.layout.compose import _pack_columns
    from paperd.layout.design import load_design
    from paperd.layout.grid import DEFAULT_GRID

    design = load_design()

    def box(n: int, story: int, ci: float, *, tail: bool = False) -> Box:
        return Box(story_id=story, slot=f"s{n}", shape="standard", cols=4, rows_in=0.0,
                   ci=ci, kind="standard", headline=f"Story {story}",
                   size=18, lines=[f"Story {story}"], words=200, text="Copy.",
                   continues_from=1 if tail else None)

    # every story is split: a head and a tail with the same story_id, interleaved
    boxes = []
    n = 0
    for story in range(1, 13):
        boxes.append(box(n, story, 18.0))
        n += 1
        boxes.append(box(n, story, 6.0, tail=True))
        n += 1

    pages = _pack_columns(boxes, "front", 1, DEFAULT_GRID, design)
    assert pages, "the packer produced nothing"

    for page in pages:
        seen: dict[int, int] = {}
        for b in page.boxes:
            if b.story_id:
                seen[b.story_id] = seen.get(b.story_id, 0) + 1
        twice = {k: v for k, v in seen.items() if v > 1}
        assert not twice, f"page {page.number} carries {twice} twice"

    # and nothing was lost in the process
    placed = sum(len(p.boxes) for p in pages)
    assert placed == len(boxes), f"{placed} boxes placed out of {len(boxes)}"


def test_autofit_cannot_reintroduce_a_duplicate_story():
    """autofit runs AFTER compose, so it can undo what compose enforced.

    It moved boxes between pages with no check at all, and put back the duplicate
    compose had just removed - which the gate then refused at 6am.
    """
    from paperd.layout.autofit import finalise_pages
    from paperd.layout.design import load_design

    def box(story: int, tail: bool = False) -> dict:
        return {"story_id": story, "slot": f"s{story}", "cols": 4, "ci": 10.0,
                "headline": f"Story {story}" + (" (continued)" if tail else ""),
                "continues_from": 1 if tail else None, "continues_to": None,
                "x_in": 0.0, "y_in": 0.0, "words": 100}

    pages = [
        {"page": 1, "section": "front", "folio": "F 1", "colour": "#111",
         "boxes": [box(1), box(1, tail=True), box(2)]},        # a duplicate on p1
        {"page": 2, "section": "front", "folio": "F 2", "colour": "#111",
         "boxes": [box(3)]},
    ]
    finalise_pages(pages, load_design())

    for page in pages:
        stories = [b["story_id"] for b in page["boxes"]]
        assert len(stories) == len(set(stories)), f"page {page['page']} has {stories}"

    # the head points at the page its continuation really landed on
    head = next(b for p in pages for b in p["boxes"]
                if b["story_id"] == 1 and b["continues_from"] is None)
    tail_page = next(p["page"] for p in pages for b in p["boxes"]
                     if b["story_id"] == 1 and b["continues_from"] is not None)
    assert head["continues_to"] == tail_page


def test_a_pointer_never_sends_the_reader_backwards():
    from paperd.layout.autofit import finalise_pages
    from paperd.layout.design import load_design

    def box(story: int, tail: bool = False) -> dict:
        return {"story_id": story, "slot": f"s{story}", "cols": 4, "ci": 10.0,
                "headline": f"Story {story}" + (" (continued)" if tail else ""),
                "continues_from": 1 if tail else None, "continues_to": None,
                "x_in": 0.0, "y_in": 0.0, "words": 100}

    # the tail sits on page 1 and its head on page 2: the reader would meet the end
    # of the story before the beginning
    pages = [
        {"page": 1, "section": "front", "folio": "F 1", "colour": "#111",
         "boxes": [box(9, tail=True), box(5)]},
        {"page": 2, "section": "front", "folio": "F 2", "colour": "#111",
         "boxes": [box(9)]},
    ]
    finalise_pages(pages, load_design())

    for page in pages:
        for b in page["boxes"]:
            if b.get("continues_from") is not None:
                assert b["continues_from"] < page["page"], (
                    f"p{page['page']} says it came from p{b['continues_from']}")
            if b.get("continues_to") is not None:
                assert b["continues_to"] > page["page"], (
                    f"p{page['page']} points forward to p{b['continues_to']} wrongly")
