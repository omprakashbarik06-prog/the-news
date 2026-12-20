"""Assemble the back page.

The page is a list of blocks, each with a heading, a body and a size in column-inches.
The composer treats them as ordinary slots, so the page flows, measures and gates like
every other page in the paper.

Two rules govern the whole file:

  * a block that has nothing to say is dropped, not printed empty;
  * the Sudoku is always present. It is the one block that needs no source, and a back
    page without its puzzle is not a back page.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from paperd.widgets import sources, sudoku

log = logging.getLogger(__name__)

#: The back page: a lead read, the column, one picture, and the furniture.
LEAD_WORDS = 1500
COLUMN_WORDS = 800


@dataclass
class Block:
    kind: str                 # lead | column | picture | markets | weather | onthisday | digest | sudoku
    heading: str
    text: str = ""
    ci: float = 0.0
    byline: str = ""
    source: str = ""
    extra: dict = field(default_factory=dict)


def build_page(day: dt.date, *, digest: list[str] | None = None,
               lead: tuple[str, str] | None = None,
               column: tuple[str, str] | None = None) -> dict:
    """The back page for ``day``.

    ``lead`` and ``column`` are ``(headline, body)`` pairs the caller has already
    chosen - the layout stage passes the Speaking Tree column it picked from the
    sources, and whatever long read was selected.
    """
    blocks: list[Block] = []

    if lead and lead[1].strip():
        blocks.append(Block("lead", lead[0], lead[1],
                            ci=len(lead[1].split()) / 23.3, source="lead"))
    if column and column[1].strip():
        blocks.append(Block("column", column[0], column[1],
                            ci=len(column[1].split()) / 23.3,
                            byline="", source="speaking-tree"))

    weather = sources.weather()
    air = sources.air_quality()
    if weather or air:
        blocks.append(Block("weather", f"{sources.CITY} today",
                            "\n\n".join(x for x in (weather, air) if x), ci=4.0,
                            source="Open-Meteo"))

    prices = sources.markets()
    if prices:
        blocks.append(Block("markets", "Markets", prices, ci=9.0, source="Yahoo Finance, Frankfurter"))

    history = sources.on_this_day(day)
    if history:
        blocks.append(Block("onthisday", "On this day", history, ci=5.0, source="Wikipedia"))

    if digest:
        blocks.append(Block("digest", "In brief",
                            "\n\n".join(digest[:6]), ci=8.0, source="this edition"))

    puzzle, solution = sudoku.for_date(day)
    blocks.append(Block("sudoku", "Sudoku",
                        sudoku.as_text(puzzle), ci=6.0,
                        extra={"solution": solution, "puzzle": puzzle}))

    total = sum(b.ci for b in blocks)
    return {"edition": day.isoformat(), "page": 16, "section": "back",
            "blocks": [asdict(b) for b in blocks],
            "ci": round(total, 1), "fill": round(total / 152.0 * 100, 1)}


def write_page(page: dict, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(page, indent=2, ensure_ascii=False), encoding="utf-8")
    return len(page.get("blocks") or [])


def load_page(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
