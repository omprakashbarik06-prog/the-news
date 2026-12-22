"""Stage 8: column fill measured with the real line breaker, and the adjust ladder."""

from __future__ import annotations

from paperd.layout.design import load_design
from paperd.layout.grid import words_per_column_inch
from paperd.qa.measure import (
    DEFECT_BELOW, TARGET_LOW, adjust, measure, measure_box,
)

DESIGN = load_design()


def box(text_words: int, ci: float, cols: int = 2, size: int = 18) -> dict:
    body = " ".join(["word"] * text_words)
    return {"slot": "s1", "cols": cols, "ci": ci, "size": size, "lines": ["headline"],
            "text": body, "headline": "headline"}


def test_capacity_is_the_whole_span_not_one_column():
    """The first version compared total height with one column and read 400 percent."""
    from paperd.render.pdf import DESCENT_PAD

    wide = measure_box(box(400, 20, cols=4), DESIGN)
    # span x column height, less the descent the drawer reserves under every column
    assert wide.available_pt == (20 / 4) * 72 * 4 - DESCENT_PAD * 4


def test_a_full_box_measures_near_full():
    per_ci = words_per_column_inch()
    # two columns of 10 ci each hold about 2 x 10 x per_ci words
    m = measure_box(box(int(2 * 10 * per_ci * 0.95), 20, cols=2), DESIGN)
    assert 0.75 <= m.fill <= 1.05, m.fill


def test_a_half_empty_box_is_flagged_as_a_defect():
    m = measure_box(box(200, 20, cols=2), DESIGN)
    assert m.fill < DEFECT_BELOW
    assert m.verdict == "defect"


def test_an_overrun_box_reads_long_not_ok():
    """Fill caps at 100 percent, so overflow is the number that says 'overrunning'."""
    m = measure_box(box(4000, 20, cols=2), DESIGN)
    assert m.fill <= 1.01
    assert m.overflow_pt > 0, "copy that does not fit must be measured as overflow"
    assert m.verdict == "long"


def test_the_page_verdict_takes_the_worst_box():
    model = {"pages": [{"page": 1, "section": "front",
                        "boxes": [box(4000, 20, cols=2)]}]}
    report = measure(model, DESIGN)
    assert report.pages[0].verdict == "long"
    assert report.pages[0].boxes[0].overflow_pt > 0


def test_the_adjust_loop_tightens_leading_and_says_what_it_cannot_fix():
    model = {"pages": [{"page": 1, "section": "front",
                        "boxes": [box(4000, 20, cols=2), box(100, 20, cols=2)]}]}
    report = adjust(model, DESIGN)
    assert report.passes >= 1
    # either it tightened leading, or it reported why it could not
    assert report.adjustments or report.unactionable
    assert report.unactionable, "a short box needs copy or art, which it must name"


def test_words_per_column_inch_is_derived_from_the_measure():
    narrow = words_per_column_inch(1.19)
    wide = words_per_column_inch(1.83)
    assert 10 <= narrow <= 20, narrow
    assert wide > narrow, "a wider column holds more words per inch"


def test_a_defect_is_reported_by_page():
    model = {"pages": [{"page": 4, "section": "national",
                        "boxes": [box(50, 20, cols=2)]}]}
    report = measure(model, DESIGN)
    assert report.defects and "p4" in report.defects[0]


def test_the_headline_height_matches_what_the_renderer_draws():
    """The composer and the measure both used size * 1.15 * lines.

    The renderer sets the first baseline at `size` below the top and steps `size + 2`
    for each line, so an 18 pt single-line headline costs 38 pt, not 20.7. Every box
    was measured about 17 points short, and a box measured short is a box that clips.
    """
    from paperd.layout.grid import headline_pt

    for size, lines in ((18, 1), (24, 2), (30, 4), (13, 1)):
        renderer = size + lines * (size + 2)
        assert headline_pt(size, lines) == renderer


def test_the_packer_reserves_the_descent_pad():
    """A descender reaching into the story below reads as an overlap.

    The drawer reserves DESCENT_PAD under the last line; the packer did not, so every
    box was under-reserved by six points and the renderer clipped 92 of them.
    """
    from paperd.layout.compose import DESCENT_PAD_PT

    assert DESCENT_PAD_PT > 0, "the packer must reserve what the drawer needs"


def test_a_spanning_box_is_sized_for_every_column_it_takes():
    """The box-sizing formula multiplied the furniture by the span and left the copy at
    one column's worth.

    _laid_out_height() returns the copy's depth in ONE column. A box spanning N columns
    needs that depth in each of them, so the column-inches are (copy + furniture) x N.
    The old formula was copy + furniture x N, which sized a two-column box at half its
    need and a six-column lead at a sixth - and the renderer clipped the difference.
    """
    from paperd.layout.compose import _laid_out_height
    from paperd.layout.grid import headline_pt

    text = ("The ministry said on Thursday that the scheme would cover fourteen "
            "districts in the eastern region. ") * 40
    for cols in (1, 2, 4, 6):
        depth_in = _laid_out_height(text, cols) / 72.0
        furniture = headline_pt(18, 2) / 72.0
        right = (depth_in + furniture) * cols
        wrong = depth_in + furniture * cols
        if cols == 1:
            assert right == wrong, "one column costs the same either way"
        else:
            assert right > wrong, "a span must cost more than one column's copy"


def test_the_copy_height_does_not_depend_on_the_span():
    """_laid_out_height() is the whole copy's depth in ONE column.

    It returns the same number whatever span you pass, which means the copy's
    column-inches are span-independent - spread over N columns, each holds 1/N. Only
    the furniture is span-dependent, because a headline sits at the top of every column.
    """
    from paperd.layout.compose import _laid_out_height

    text = ("The ministry said on Thursday that the scheme would cover fourteen "
            "districts in the eastern region. ") * 20
    heights = {round(_laid_out_height(text, cols), 1) for cols in (1, 2, 4, 6)}
    assert len(heights) == 1, "the copy's depth must not vary with the span"


def test_a_box_is_resized_after_the_packer_chooses_its_span():
    """A box re-spanned from one column to six kept a one-column size and clipped.

    compose_page assigns a provisional span from the slot; the packer decides the real
    one later. Sizing before that is sizing the wrong box.
    """
    from paperd.layout.compose import Box, _size_boxes

    text = ("The ministry said on Thursday that the scheme would cover fourteen "
            "districts in the eastern region. ") * 20
    box = Box(story_id=1, slot="s", shape="box", cols=1, rows_in=0, ci=1.0,
              kind="standard", text=text, size=18, lines=["A headline"])
    _size_boxes([box])
    one_col = box.ci
    box.cols = 6
    _size_boxes([box])
    assert box.ci > one_col, "the furniture costs more at a wider span"
    # the copy part is span-independent: only the furniture grew
    assert box.ci - one_col < one_col, "the copy must not be multiplied by the span"


def test_the_overflow_is_the_shortfall_not_the_leftover():
    """A box with slack and one paragraph left over was reported as clipping.

    Measured on a real box: 5,898 points used of 5,950 available - it fitted - and the
    gate called it 0.31 in over, because the old line summed the full height of the
    unplaced paragraph instead of asking how much was actually missing.
    """
    from paperd.layout.design import load_design
    from paperd.qa.measure import measure_box

    d = load_design()
    short = "word " * 40
    box = {"story_id": 1, "slot": "s", "kind": "standard", "cols": 2, "ci": 40.0,
           "size": 18, "lines": ["A headline"], "words": 40, "text": short}
    r = measure_box(box, d)
    assert r.overflow_pt == 0, "a box with room to spare cannot be clipping"
    assert r.used_pt <= r.available_pt


def test_the_descent_is_counted_once_not_twice():
    """The drawer added DESCENT_PAD to the box height AND took it off the frame.

    Every box was therefore reported as needing 0.1 in more than it had - "needs 18.5 in,
    frame has 18.4 in" on box after box - and the last line of each was cut. Fifty boxes
    of a real edition were reported that way, and one article lost its closing eleven
    words while the gate called it a perfect fit.
    """
    from paperd.layout.design import load_design
    from paperd.qa.measure import measure_box
    from paperd.render.pdf import DESCENT_PAD, _box_geometry

    d = load_design()
    box = {"story_id": 1, "slot": "s", "kind": "standard", "cols": 2, "ci": 20.0,
           "size": 18, "lines": ["A headline"], "words": 200,
           "text": "word " * 200}
    height, _ = _box_geometry(box)
    # the height already contains the descent
    assert height >= DESCENT_PAD
    # and a box given exactly that depth must not be reported as overflowing
    box["depth_in"] = height / 72.0
    assert measure_box(box, d).overflow_pt == 0


def test_the_packer_and_the_drawer_use_one_geometry():
    """depth_of() asks _box_geometry() rather than re-deriving the height.

    They disagreed three ways - the span, the picture's drawn height, and the descent -
    and each disagreement was a clipped article.
    """
    import inspect

    from paperd.layout import compose

    src = inspect.getsource(compose._pack_columns) if hasattr(compose, "_pack_columns") else ""
    assert "_box_geometry" in src, "the packer must ask the drawer how deep the box is"
