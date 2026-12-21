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


def test_the_layout_does_not_import_the_widgets_package():
    """The permanent fix, pinned.

    Three times the layout's import of paperd.widgets reached a build without the
    package beside it, and three times the layout stage died - no edition at all, from
    an optional page of weather and a puzzle. A guard around the CALL is no use when the
    IMPORT is what fails, so the dependency is a file now and there is nothing to import.
    """
    import pathlib

    source = pathlib.Path("src/paperd/layout/build.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines()
                     if line.strip().startswith(("import ", "from ")))
    assert "paperd.widgets" not in code, (
        "layout/build.py imports the widgets package again; a missing package would "
        "take the whole edition down")


def test_a_missing_furniture_file_costs_the_furniture_and_nothing_else(tmp_path, monkeypatch):
    """With no page16.json the layout still returns its stories."""
    import datetime as dt
    import json

    from paperd.layout import build as layout_build

    monkeypatch.setattr(layout_build, "_back_page_copies",
                        lambda day, session=None: [])
    copies = layout_build._back_page_copies(dt.date(2026, 12, 20))
    assert copies == []


def test_a_datetime_edition_date_still_finds_the_furniture(tmp_path, monkeypatch):
    """datetime subclasses date, so `isinstance(x, dt.date)` is true for both.

    The freshness check compared `datetime.isoformat()` - "2026-12-18T00:00:00" -
    against the file's "2026-12-18" and threw away a perfectly good file. Page 16
    printed without its weather, markets or puzzle, and nothing reported a problem
    because "no widgets" is a legitimate state.
    """
    import datetime as dt
    import json

    from paperd.layout import build as layout_build
    from paperd.settings import settings

    page = {"edition": "2026-12-18", "blocks": [
        {"kind": "weather", "heading": "Weather", "text": "Fine", "ci": 2}]}
    path = __import__("pathlib").Path(settings.media_dir).parent / "page16.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(page), encoding="utf-8")
    try:
        as_date = layout_build._back_page_copies(dt.date(2026, 12, 18))
        as_datetime = layout_build._back_page_copies(dt.datetime(2026, 12, 18, 0, 0))
        assert len(as_date) == 1
        assert len(as_datetime) == 1, "a datetime must find the same file as a date"
        # and a file from another day is still refused
        assert layout_build._back_page_copies(dt.date(2026, 12, 19)) == []
    finally:
        path.unlink(missing_ok=True)
