"""Measure how much of every column is actually used, and keep the record.

Ink depth lies. A page can reach the bottom margin while half of it is white, because a
picture slot was reserved and left empty - which is exactly what the first released
editions looked like. This measures the thing the reader sees: for every column, how
far down the page the type actually runs.

The numbers are stored, not just printed. A measurement that only exists in a CI log is
gone the moment the log rotates, and the question that matters is not "how full is
today's page" but "is the paper getting emptier over the last two weeks".
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paperd.store.models import PageFill

MM = 72 / 25.4
COLUMNS = 8
MEASURE_IN = 1.60
GUTTER_PT = 10.0
SIDE_MARGIN_MM = 15
TOP_MARGIN_MM = 14
BOTTOM_MARGIN_MM = 18

#: The band a page is expected to land in. Below it the page has a hole; above it the
#: page is over-set and reads as crammed.
TARGET_LOW = 95.0
TARGET_HIGH = 98.5
#: No single page may fall below this, whatever the mean says. 80 rather than 85: a
#: page whose last column ends a story early is a page, not a defect, and a floor that
#: fails on a good edition is a floor people learn to ignore.
PAGE_FLOOR = 80.0


@dataclass(slots=True)
class PageFillMeasurement:
    page: int
    fill: float
    empty_columns: int = 0


@dataclass(slots=True)
class FillReport:
    pages: list[PageFillMeasurement] = field(default_factory=list)
    edition_date: dt.date | None = None

    @property
    def mean(self) -> float:
        return sum(p.fill for p in self.pages) / len(self.pages) if self.pages else 0.0

    @property
    def worst(self) -> float:
        return min((p.fill for p in self.pages), default=0.0)

    @property
    def empty_columns(self) -> int:
        return sum(p.empty_columns for p in self.pages)

    def summary(self) -> str:
        return (f"{len(self.pages)} pages, mean {self.mean:.1f}%, "
                f"worst page {self.worst:.1f}%, {self.empty_columns} empty column(s)")

    def verdict(self, *, low: float = TARGET_LOW, high: float = TARGET_HIGH,
                floor: float = PAGE_FLOOR) -> tuple[bool, list[str]]:
        problems: list[str] = []
        if self.mean < low:
            problems.append(f"mean fill {self.mean:.1f}% is below {low:.1f}%")
        if self.mean > high:
            problems.append(f"mean fill {self.mean:.1f}% is above {high:.1f}% - over-set")
        if self.worst < floor:
            problems.append(f"a page sits at {self.worst:.1f}%, below the {floor:.0f}% floor")
        return (not problems), problems


def measure_pdf(path: Path) -> FillReport:
    """Read the finished PDF and measure every column of every page."""
    import pymupdf

    report = FillReport()
    with pymupdf.open(path) as doc:
        width, height = doc[0].rect.width, doc[0].rect.height
        left = SIDE_MARGIN_MM * MM
        right = width - SIDE_MARGIN_MM * MM
        top = TOP_MARGIN_MM * MM
        bottom = height - BOTTOM_MARGIN_MM * MM
        column = MEASURE_IN * 72
        columns = [(left + i * (column + GUTTER_PT), left + i * (column + GUTTER_PT) + column)
                   for i in range(COLUMNS)]
        frame = bottom - top
        if frame <= 0:
            return report

        for number, page in enumerate(doc, 1):
            words = [w for w in page.get_text("words")
                     if top - 2 < w[1] < bottom + 2 and not w[4].isdigit()]
            fills: list[float] = []
            empty = 0
            for x0, x1 in columns:
                inside = [w for w in words if w[0] >= x0 - 4 and w[2] <= x1 + 4]
                if not inside:
                    empty += 1
                low = max((w[3] for w in inside), default=top)
                fills.append((low - top) / frame * 100)
            report.pages.append(PageFillMeasurement(
                page=number, fill=sum(fills) / len(fills), empty_columns=empty))
    return report


def ensure_table(session: Session) -> None:
    """Create the table if this database predates it.

    A cached database restored from an earlier run has no page_fills table, and a
    measurement step that crashes on it takes the whole 6am run down. The table is
    created on demand instead of relying on `init` having run against this file.
    """
    PageFill.__table__.create(session.get_bind(), checkfirst=True)


def record(session: Session, report: FillReport, edition_date: dt.date,
           pdf: Path | None = None) -> int:
    """Store one row per page, replacing anything already recorded for that date."""
    ensure_table(session)
    session.execute(PageFill.__table__.delete().where(PageFill.edition_date == edition_date))
    for measured in report.pages:
        session.add(PageFill(
            edition_date=edition_date, page=measured.page,
            fill=round(measured.fill, 2), empty_columns=measured.empty_columns,
            pdf_size_mb=round(pdf.stat().st_size / 1e6, 2) if pdf and pdf.exists() else None,
        ))
    session.commit()
    return len(report.pages)


def history(session: Session, limit: int = 14) -> list[tuple[dt.date, float, float, int]]:
    """Mean and worst fill per edition, newest first - the trend, not the snapshot."""
    ensure_table(session)
    rows = session.execute(
        select(PageFill.edition_date,
               func.avg(PageFill.fill),
               func.min(PageFill.fill),
               func.count(PageFill.page))
        .group_by(PageFill.edition_date)
        .order_by(PageFill.edition_date.desc())
        .limit(limit)
    ).all()
    return [(d, float(mean), float(worst), int(pages)) for d, mean, worst, pages in rows]
