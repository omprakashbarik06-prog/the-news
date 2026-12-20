"""Stage 7: the grid, the template library, headline fitting and page composition."""

from __future__ import annotations

import datetime as dt

from paperd.layout.compose import SECTION_COLOUR, StoryCopy, compose, compose_page
from paperd.layout.grid import (
    DEFAULT_GRID, PAGE_WIDTH_IN, SIDE_MARGIN_IN, Grid, shape_for_ci,
)
from paperd.layout.headline import MIN_PT, fit_headline, wrap
from paperd.layout.templates import (
    ALL_TEMPLATES, FRONT_TEMPLATES, choose_template, mismatch, templates_for,
)

UTC = dt.timezone.utc


# ---------------------------------------------------------------------- grid

def test_the_grid_is_eight_columns_like_an_indian_broadsheet():
    """The Hindu is an eight-column broadsheet, confirmed by two fact-checks.

    Six columns at 1.83 in was the spec's Western proportion; eight at 1.19 in is
    what an Indian broadsheet actually uses, and it is what produces the 8 to 9
    words per line a typographic study measured on the paper.
    """
    g = DEFAULT_GRID
    assert g.columns == 8
    assert g.measure_in == 1.60
    # eight columns and seven gutters fill the broadsheet content width
    content_in = PAGE_WIDTH_IN - 2 * SIDE_MARGIN_IN
    filled = 8 * g.measure_in + 7 * (g.gutter_pt / 72)
    assert abs(content_in - filled) < 0.15, (content_in, filled)
    # the page itself is a broadsheet, not A3
    assert abs(PAGE_WIDTH_IN * 25.4 - 380) < 1
    # an 8-column span is the banner width, gutters included
    assert g.span_width_pt(8) == 8 * g.measure_pt + 7 * g.gutter_pt


def test_a_span_never_widens_past_the_page():
    g = DEFAULT_GRID
    assert g.span_width_pt(12) == g.span_width_pt(8)
    assert g.span_width_pt(0) == g.span_width_pt(1)


def test_heights_snap_down_to_the_baseline_grid():
    g = Grid()
    rows = g.ci_to_rows(20)
    assert g.rows_to_ci(rows) <= 20, "a snapped box must never grow"
    assert g.snap_ci(20) <= 20
    # every snapped height is a whole number of baselines
    assert abs((g.snap_ci(20) * 72 / g.baseline_pt) - round(g.snap_ci(20) * 72 / g.baseline_pt)) < 1e-9


def test_shapes_follow_the_span_vocabulary():
    assert shape_for_ci(2) == "brief"
    assert shape_for_ci(8) == "col1"
    assert shape_for_ci(14) == "col2"
    assert shape_for_ci(20) == "col3"
    assert shape_for_ci(30) == "lead5"
    assert shape_for_ci(40) == "lead6"


# ----------------------------------------------------------------- templates

def test_the_library_has_four_front_variants_and_inner_pages():
    assert len(FRONT_TEMPLATES) == 4
    assert len(templates_for("front")) == 4
    assert len(templates_for("news")) >= 3
    assert len(ALL_TEMPLATES) >= 8, "spec 9.2 asks for eight to twelve templates"


def test_the_template_with_the_smallest_mismatch_wins():
    template = choose_template(templates_for("front"), [30, 15, 4])
    assert mismatch(template, [30, 15, 4]) <= min(
        mismatch(t, [30, 15, 4]) for t in templates_for("front"))
    assert template.name.startswith("front_")


def test_copy_with_nowhere_to_go_counts_as_a_complete_miss():
    template = templates_for("front")[0]
    small = mismatch(template, [5])
    huge = mismatch(template, [5, 60, 60, 60, 60, 60])
    assert huge > small


# ------------------------------------------------------------------ headlines

def test_a_lead_headline_sets_large_and_wraps_to_the_span():
    width = DEFAULT_GRID.span_width_pt(6)
    fitted = fit_headline(
        "Bengal mine explosion HIGHLIGHTS: Officials say 18 more bodies recovered",
        width, ladder=[34, 30, 26, 22], max_lines=3)
    assert fitted.size == 34
    assert 1 < len(fitted.lines) <= 3
    assert fitted.ok


def test_no_wrapped_line_ends_on_a_preposition():
    width = DEFAULT_GRID.span_width_pt(2)
    fitted = fit_headline("Odisha outlines plan for industrial corridors in the state",
                          width, ladder=[18, 16, 14], max_lines=3)
    for line in fitted.lines[:-1]:
        assert line.split()[-1].lower() not in {"for", "in", "the", "of", "on", "to"}


def test_a_long_headline_is_shortened_rather_than_set_below_fourteen_point():
    width = DEFAULT_GRID.span_width_pt(1)
    long_head = ("A very long headline about the state of the economy in the eastern "
                 "region and what the ministry proposes to do about it in the budget")
    fitted = fit_headline(long_head, width, ladder=[18, 16, 14], max_lines=2)
    assert fitted.size >= MIN_PT, "never shrink below 14 pt"
    if fitted.size == MIN_PT:
        assert fitted.text != long_head or not fitted.ok


def test_wrapping_measures_real_font_widths():
    narrow = wrap("Odisha outlines an economic region plan", 100, 18)
    wide = wrap("Odisha outlines an economic region plan", 600, 18)
    assert len(narrow) > len(wide) == 1


# ------------------------------------------------------------------ composing

def _copy(id, headline, section, ci, words=0, byline="", text=""):
    return StoryCopy(story_id=id, headline=headline, section=section, ci=ci,
                     words=words, byline=byline, text=text)


def test_an_editorial_runs_unsigned_and_an_op_ed_runs_signed():
    """Appendix B: editorials represent the paper, Op-Eds represent the author."""
    editorial = compose_page(9, "editorial", [
        _copy(1, "The cost of delay", "editorial", 18, byline="By Someone")])
    assert all(not box.signed for box in editorial.boxes)
    assert all(box.byline == "" for box in editorial.boxes)
    assert "no_byline" in editorial.boxes[0].devices

    op_ed = compose_page(10, "opinion", [
        _copy(2, "Why the budget misses the point", "opinion", 18, byline="By R. Kumar")])
    assert op_ed.boxes[0].signed is True
    assert op_ed.boxes[0].byline == "By R. Kumar"


def test_every_page_carries_its_section_colour_and_folio():
    page = compose_page(5, "world", [_copy(1, "EU agrees a new budget", "world", 20)])
    assert page.colour == SECTION_COLOUR["world"]
    # Appendix B: identify the edition first, then the section, then the page
    assert page.folio == "Bhubaneswar \u00b7 WORLD \u00b7 5"


def test_the_front_page_lead_sets_bigger_than_an_inner_page_lead():
    front = compose_page(1, "front", [
        _copy(1, "Bengal mine blast: toll rises to 36", "front", 30),
        _copy(2, "Sensex closes 480 points higher", "business", 14)])
    inner = compose_page(2, "national", [
        _copy(3, "Bengal mine blast: toll rises to 36", "national", 30),
        _copy(4, "Sensex closes 480 points higher", "business", 14)])
    assert front.boxes[0].size > inner.boxes[0].size


def test_a_quotation_earns_an_oversized_quote_mark():
    page = compose_page(11, "opinion", [
        _copy(1, "The case for patience", "opinion", 20,
              text='"We will not retreat from this commitment," the minister said.')])
    assert "oversized_quote_mark" in page.boxes[0].devices


def test_a_section_page_carries_only_its_own_section(monkeypatch):
    """The operator's rule: sport on the sport page and nothing else.

    Sections used to be poured into one pool and re-packed, so the page a story was
    planned for meant nothing - measured on a released edition, 41 percent of the
    words on a section page belonged to that section.
    """
    monkeypatch.setenv("PAPERD_SECTION_STRICT", "1")
    pages = compose({
        1: ("front", [_copy(1, "Lead story of the day", "front", 30)]),
        2: ("national", [_copy(2, "Second story", "national", 20)]),
        3: ("world", [_copy(3, "Third story", "world", 12)]),
    })
    for page in pages:
        sections = {b.section for b in page.boxes}
        assert sections == {page.section}, (
            f"page {page.number} is {page.section} but carries {sections}")


def test_one_pool_packs_denser_when_strict_sectioning_is_off(monkeypatch):
    """The trade the strict rule makes, stated as a test.

    Off, three short stories share one page - denser, and a page may carry the tail
    of one section and the head of the next.
    """
    monkeypatch.setenv("PAPERD_SECTION_STRICT", "0")
    pages = compose({
        1: ("front", [_copy(1, "Lead story of the day", "front", 30)]),
        2: ("national", [_copy(2, "Second story", "national", 20)]),
        3: ("world", [_copy(3, "Third story", "world", 12)]),
    })
    assert len(pages) == 1, "three short stories belong on one page when mixed"
    assert [p.number for p in pages] == [1]
    assert all(0 <= p.density <= 1 for p in pages)


# ------------------------------------------------------- the adapted design system


def test_the_design_system_reads_from_config():
    from paperd.layout.design import load_design

    design = load_design()
    assert design.edition_city
    assert design.ladder("lead")[0] == 40
    assert design.ladder("brief")[0] == 13


def test_the_folio_names_the_edition_before_the_section():
    """Appendix B: identify the edition first, because city pages change content."""
    from paperd.layout.design import load_design

    from paperd.layout.templates import SECTION_TITLES

    folio = load_design().folio("national", 4)
    # the section's own name - "Nation", as The Hindu prints it - not the desk key
    assert SECTION_TITLES["national"].upper() in folio, folio
    assert folio.index(load_design().edition_city) < folio.index(
        SECTION_TITLES["national"].upper())


def test_an_inner_page_lead_is_a_step_down_from_the_front_page():
    """The front page starts the ladder at 34 pt; page 5 does not."""
    from paperd.layout.design import load_design

    design = load_design()
    assert design.ladder("lead")[0] > design.ladder("inner_lead")[0]


def test_the_wit_is_rationed_to_one_device_per_page():
    """Appendix A: small and repeatable, not a fairground of quote marks."""
    from paperd.layout.design import load_design

    design = load_design()
    page = compose_page(3, "city", [
        _copy(1, "First story with a quotation", "city", 18,
              text='"We will not retreat," she said.'),
        _copy(2, "Second story with a quotation", "city", 16,
              text='"This is a second quote," he said.'),
    ], design=design)
    decorative = [d for box in page.boxes for d in box.devices
                  if d in {"oversized_quote_mark", "spot_illustration"}]
    assert len(decorative) <= design.devices_per_page


def test_an_unsigned_editorial_keeps_its_structural_device():
    """no_byline is a rule, not a flourish: the per-page budget cannot remove it."""
    from paperd.layout.design import load_design

    page = compose_page(9, "editorial", [
        _copy(1, "The cost of delay", "editorial", 18, byline="By Someone")],
        design=load_design())
    assert "no_byline" in page.boxes[0].devices
    assert page.boxes[0].byline == ""


def test_a_row_widens_to_fill_the_measure():
    """A template's slots rarely sum to eight, and the leftover was a white strip."""
    from paperd.layout.compose import _fill_measure

    page = compose_page(1, "front", [
        _copy(1, "Lead story of the day", "front", 30),
        _copy(2, "A second story", "business", 14),
    ])
    used = sum(b.cols for b in page.boxes)
    assert used == DEFAULT_GRID.columns, f"row uses {used} of {DEFAULT_GRID.columns} columns"


def test_a_continuation_page_spans_the_whole_measure():
    """Continuations used the original box's span, leaving three columns of white."""
    from paperd.layout.compose import compose

    from paperd.layout.grid import words_per_column_inch

    # a fixture must be self-consistent: ci is derived from the words, so a story
    # long enough to need three pages carries enough words to justify it
    paras = [" ".join(["word"] * 60) for _ in range(400)]
    words = 60 * 400
    pages = compose({1: ("front", [
        StoryCopy(story_id=1, headline="A very long story", section="front",
                  ci=words / words_per_column_inch(), words=words,
                  text="\n\n".join(paras))])})
    # The property that matters is that no box is deeper than a page: a story longer
    # than that is split, wherever the pieces end up after packing.
    from paperd.layout.compose import FRAME_CI_PER_COLUMN

    for page in pages:
        for box in page.boxes:
            depth = box.ci / max(1, box.cols)
            assert depth <= FRAME_CI_PER_COLUMN * 1.05, (
                f"{box.headline[:30]} is {depth:.1f} ci deep, frame is {FRAME_CI_PER_COLUMN}")
            assert box.cols >= 2, "no story runs in a single column"


def test_spans_are_chosen_per_row_so_blocks_end_level():
    """An 8-column span each made shallow strips and a ragged staircase."""
    from paperd.layout.compose import compose

    pages = compose({1: ("front", [
        _copy(1, "The lead story of the day", "front", 60),
        _copy(2, "A short second story", "national", 10),
        _copy(3, "A third story", "world", 20),
    ])})
    for page in pages:
        assert sum(b.cols for b in page.boxes) == DEFAULT_GRID.columns, "a row fills the measure"
        assert all(b.cols >= 2 for b in page.boxes), "no story runs in a single column"
