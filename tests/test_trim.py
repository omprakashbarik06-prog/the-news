"""A thin tail page costs more than it earns.

A section that ends on a part-filled page drags the whole paper's mean down, and adding
more copy cannot fix it: content and pages grow together, so the ratio stands still.
Measured on a real edition: lowering the word floor from 250 to 60 took the paper from
78 percent to 67 - more stories, more pages, same white space. What raises the ratio is
printing FEWER, fuller pages.
"""

from __future__ import annotations

from paperd.layout.compose import FRAME_CI_PER_COLUMN, _packed_fill
from paperd.layout.compose import Box, Page


def _box(story: int, depth: float) -> Box:
    box = Box(story_id=story, slot=f"s{story}", shape="standard", cols=2,
              rows_in=0.0, ci=depth, kind="standard")
    box.y_in = 0.0
    box.depth_in = depth
    return box


def _page(number: int, depth: float) -> Page:
    return Page(number=number, section="national", template="t", folio="f",
                colour="#111", boxes=[_box(number, depth)])


def test_a_full_page_measures_full():
    assert _packed_fill(_page(1, FRAME_CI_PER_COLUMN)) == 100.0


def test_a_half_page_measures_half():
    assert abs(_packed_fill(_page(1, FRAME_CI_PER_COLUMN / 2)) - 50.0) < 0.01


def test_an_empty_page_measures_nothing():
    empty = Page(number=1, section="national", template="t", folio="f", colour="#111")
    assert _packed_fill(empty) == 0.0


def test_the_trim_condition_drops_a_thin_tail_only_when_the_rest_is_full():
    """The rule the composer applies, stated where it can be checked."""
    trim, keep = 95.0, 90.0
    full, thin = _page(1, FRAME_CI_PER_COLUMN), _page(2, FRAME_CI_PER_COLUMN * 0.30)

    # two full pages and a thin tail: the tail goes
    packed = [full, _page(3, FRAME_CI_PER_COLUMN), thin]
    while (len(packed) > 1 and _packed_fill(packed[-1]) < trim
           and all(_packed_fill(p) >= keep for p in packed[:-1])):
        packed.pop()
    assert len(packed) == 2
    assert all(_packed_fill(p) >= trim for p in packed)

    # every page thin: cutting shorter does not make it fuller, so nothing goes
    packed = [thin, thin]
    while (len(packed) > 1 and _packed_fill(packed[-1]) < trim
           and all(_packed_fill(p) >= keep for p in packed[:-1])):
        packed.pop()
    assert len(packed) == 2, "a section that is thin throughout keeps its pages"
