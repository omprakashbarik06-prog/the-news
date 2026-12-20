"""A Sudoku, generated. No licence, no syndication, no same-puzzle-twice.

A newspaper's puzzle is the one piece of the page that can be made from nothing, so it
is: a full grid is generated, cells are removed symmetrically until the puzzle is hard
enough, and the answer is kept for the solutions column. Deterministic from the date,
so rebuilding an edition produces the same puzzle.
"""

from __future__ import annotations

import datetime as dt
import random

SIZE = 9
BOX = 3
#: how many cells to leave filled. 30-35 is a hard puzzle, 40 an easy one.
CLUES = 32


def _solve(grid: list[list[int]]) -> bool:
    for r in range(SIZE):
        for c in range(SIZE):
            if grid[r][c]:
                continue
            digits = list(range(1, SIZE + 1))
            random.shuffle(digits)
            for d in digits:
                if _fits(grid, r, c, d):
                    grid[r][c] = d
                    if _solve(grid):
                        return True
                    grid[r][c] = 0
            return False
    return True


def _fits(grid: list[list[int]], row: int, col: int, value: int) -> bool:
    for i in range(SIZE):
        if grid[row][i] == value or grid[i][col] == value:
            return False
    br, bc = (row // BOX) * BOX, (col // BOX) * BOX
    for r in range(br, br + BOX):
        for c in range(bc, bc + BOX):
            if grid[r][c] == value:
                return False
    return True


def generate(seed: int | str | None = None, clues: int = CLUES) -> tuple[list[list[int]], list[list[int]]]:
    """Return ``(puzzle, solution)``. Cells are removed in mirrored pairs."""
    rng = random.Random(seed)
    state = random.getstate()
    random.seed(seed)
    try:
        solution = [[0] * SIZE for _ in range(SIZE)]
        _solve(solution)
        puzzle = [row[:] for row in solution]
        cells = [(r, c) for r in range(SIZE) for c in range(SIZE)]
        rng.shuffle(cells)
        filled = SIZE * SIZE
        for r, c in cells:
            if filled <= clues:
                break
            mirror = (SIZE - 1 - r, SIZE - 1 - c)
            for rr, cc in {(r, c), mirror}:
                if puzzle[rr][cc]:
                    puzzle[rr][cc] = 0
                    filled -= 1
        return puzzle, solution
    finally:
        random.setstate(state)


def for_date(day: dt.date) -> tuple[list[list[int]], list[list[int]]]:
    """The same puzzle for the same date, on every machine."""
    return generate(seed=day.toordinal())


def as_text(grid: list[list[int]], blank: str = "\u00b7") -> str:
    """The grid as monospaced text, boxes separated, for a plain slot."""
    out: list[str] = []
    for r in range(SIZE):
        if r and r % BOX == 0:
            out.append("\u2500" * 21)
        cells = []
        for c in range(SIZE):
            if c and c % BOX == 0:
                cells.append("\u2502")
            cells.append(str(grid[r][c]) if grid[r][c] else blank)
        out.append(" ".join(cells))
    return "\n".join(out)
