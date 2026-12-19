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
