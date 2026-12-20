"""The back page's furniture: generated, never required, and never able to stop a paper.

Weather, markets, On This Day and the Sudoku are not journalism. They are built at
build time, handed to the composer as slots, and a widget that cannot answer is left out
of the page rather than allowed to raise. The Sudoku is the exception: it needs no
source, so it is always there.
"""

from __future__ import annotations

import datetime as dt

from paperd.widgets import build_page
from paperd.widgets import sources, sudoku


def test_the_same_date_gives_the_same_puzzle():
    """A rebuild must not print a different Sudoku."""
    a, _ = sudoku.for_date(dt.date(2026, 12, 20))
    b, _ = sudoku.for_date(dt.date(2026, 12, 20))
    assert a == b
    c, _ = sudoku.for_date(dt.date(2026, 12, 21))
    assert a != c, "a different day must give a different puzzle"


def test_the_puzzle_is_a_valid_grid_with_the_expected_number_of_clues():
    puzzle, solution = sudoku.for_date(dt.date(2026, 12, 20))
    assert len(puzzle) == 9 and all(len(row) == 9 for row in puzzle)
    clues = sum(1 for row in puzzle for v in row if v)
    assert 25 <= clues <= 40, f"{clues} clues is not a playable puzzle"
    # every clue is consistent with the solution
    for r in range(9):
        for c in range(9):
            assert puzzle[r][c] in (0, solution[r][c])
    # and the solution is a real Latin square
    for i in range(9):
        assert set(solution[i]) == set(range(1, 10))
        assert {solution[r][i] for r in range(9)} == set(range(1, 10))


def test_the_page_always_carries_its_puzzle(monkeypatch):
    """Every network widget can fail; the Sudoku cannot, because it needs no source."""
    monkeypatch.setattr(sources, "weather", lambda: "")
    monkeypatch.setattr(sources, "air_quality", lambda: "")
    monkeypatch.setattr(sources, "markets", lambda: "")
    monkeypatch.setattr(sources, "on_this_day", lambda day: "")
    page = build_page(dt.date(2026, 12, 20))
    kinds = [b["kind"] for b in page["blocks"]]
    assert kinds == ["sudoku"], f"with every source down the page still has its puzzle, got {kinds}"


def test_a_widget_that_cannot_answer_is_left_out_not_raised(monkeypatch):
    """A dead API must cost the box, not the edition."""
    def boom(*a, **k):
        raise OSError("network down")
    # patch the socket, not the guard: _get is what turns a dead network into an
    # absence, and patching it out would test nothing
    monkeypatch.setattr("urllib.request.urlopen", boom)
    page = build_page(dt.date(2026, 12, 20))       # must not raise
    assert any(b["kind"] == "sudoku" for b in page["blocks"])


def test_the_page_reports_its_own_fill():
    page = build_page(dt.date(2026, 12, 20))
    assert page["ci"] > 0
    assert 0 < page["fill"] <= 100
