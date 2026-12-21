"""The grid: everything except the copy is fixed geometry.

**A broadsheet: eight columns on a 380 x 545 mm page.** The Hindu is described by two
independent fact-checks as "an eight-column broadsheet" (AFP and Alt News, both May
2026, both correcting a fake five-column page), and eight columns at 1.83 in needs a
page about 396 mm wide - wider than A3. So the page itself is a broadsheet, and the
measure falls to 1.60 in, which sets 23 characters a line: inside the 22 to 35 band
that newspaper columns are read in. On A3 the same eight columns gave 13.8 characters,
which is why the A3 pages looked choppy.

Eight columns give every span a broadsheet needs: 1 a brief, 2 a standard story, 3 a
secondary lead, 4 a lead with a photo, 5 to 6 a full-width lead, 7 to 8 a banner.

Snapping matters more than it sounds: an element that misses the baseline by 2 pt
produces a wobble down the column that readers feel without being able to name.
"""

from __future__ import annotations

from dataclasses import dataclass

COLUMNS = 8
#: An Indian broadsheet: 380 x 545 mm. 15 mm margins leave 13.78 in of content, and
#: eight columns with seven 10 pt gutters give a 1.60 in measure.
PAGE_WIDTH_IN = 380 / 25.4
PAGE_HEIGHT_IN = 545 / 25.4
SIDE_MARGIN_IN = 15 / 25.4
MEASURE_IN = 1.60
GUTTER_PT = 10.0
BASELINE_PT = 11.5
#: Column inches are 1 in of column height; the measure is the column width.
POINTS_PER_INCH = 72.0


@dataclass(slots=True)
class Grid:
    columns: int = COLUMNS
    measure_in: float = MEASURE_IN
    gutter_pt: float = GUTTER_PT
    baseline_pt: float = BASELINE_PT

    @property
    def measure_pt(self) -> float:
        return self.measure_in * POINTS_PER_INCH

    def span_width_pt(self, cols: int) -> float:
        """Width of a span, gutters included."""
        cols = max(1, min(self.columns, int(cols)))
        return cols * self.measure_pt + (cols - 1) * self.gutter_pt

    def ci_to_rows(self, ci: float) -> int:
        """Column inches to whole baseline rows, rounded down so a box never grows."""
        if ci <= 0:
            return 0
        return int((ci * POINTS_PER_INCH) // self.baseline_pt)

    def rows_to_ci(self, rows: int) -> float:
        return (rows * self.baseline_pt) / POINTS_PER_INCH

    def snap(self, pt: float) -> float:
        """Snap a vertical position to the baseline grid."""
        return round(pt / self.baseline_pt) * self.baseline_pt

    def snap_ci(self, ci: float) -> float:
        """Snap a column-inch height to the baseline grid, never rounding up."""
        return self.rows_to_ci(self.ci_to_rows(ci))


DEFAULT_GRID = Grid()


def headline_pt(size: float, lines: int) -> float:
    """Vertical space the headline takes, in points, exactly as the renderer draws it.

    The renderer sets the first line's baseline at ``size`` below the top and then
    steps ``size + 2`` for each line, so the block is ``size + lines * (size + 2)``.
    Both the composer and the measure used ``size * 1.15 * lines`` instead, which is
    about 17 points short at 18 pt - and a box measured short is a box that clips.
    """
    lines = max(1, int(lines))
    return float(size) + lines * (float(size) + 2.0)


def wpc() -> int:
    """Words to the column-inch, as a whole number, for every stage that needs it.

    Editorial sizing, copydesk fitting and layout estimation all ask this. They used to
    each carry their own default of 35 - a figure from a different page size - which made
    every story look 50 per cent shorter than it sets and every box over-reserve its
    space. There is one answer and it comes from the type.
    """
    return int(round(words_per_column_inch()))


def words_per_column_inch(measure_in: float = MEASURE_IN, size: float = 9.0,
                          leading: float = 11.0) -> float:
    """How many words one column-inch actually holds at this measure and type size.

    Spec Appendix B's 35 assumes its own 1.83 in column, and the 18 this docstring used
    to quote came from the 1.19 in A3 measure this paper no longer uses - a stale number
    that a review then read as the truth. Neither is right for the broadsheet. Measured
    at the type actually set: 23.3 words to the column-inch at a 1.60 in measure and
    9/11 type. This function is the only place that number comes from; nothing else may
    hard-code a guess at it.
    """
    from reportlab.pdfbase.pdfmetrics import stringWidth

    from paperd.render.fonts import register_all

    font = register_all()["serif_body"].name
    sample = ("The Centre on Thursday approved a scheme covering fourteen districts of "
              "the eastern region, with the first instalment released in January and "
              "the remainder spread across three financial years beginning in April.")
    words = sample.split()
    width = measure_in * 72
    lines, current = 0, ""
    for word in words:
        trial = f"{current} {word}".strip()
        if stringWidth(trial, font, size) <= width:
            current = trial
        else:
            lines += 1
            current = word
    lines += 1
    return round((len(words) / lines) * (72 / leading), 1)


def shape_for_ci(ci: float) -> str:
    """The named span a block of this length wants, in an eight-column page."""
    if ci <= 3:
        return "brief"
    if ci <= 9:
        return "col1"
    if ci <= 16:
        return "col2"
    if ci <= 24:
        return "col3"
    if ci <= 32:
        return "lead5"
    return "lead6"
