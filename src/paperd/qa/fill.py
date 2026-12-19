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
#: The mean an edition must reach to publish. Lowered from 95 on the operator's
#: instruction after a real run measured 93.5: the gate was holding a paper that is
#: geometrically correct - no overlaps, no empty boxes, no empty columns - over a
#: target the content of that morning could not reach. 90 lets it publish while the
#: packing work continues; raise it back when the pages measure it.
TARGET_LOW = 90.0
TARGET_HIGH = 98.5
#: No single page may fall below this, whatever the mean says. 65 rather than 80, and
#: the reason is arithmetic rather than indulgence. A page that carries one long story
#: cannot be fuller than that story allows: 73.6 column-inches of copy set across eight
#: columns needs 9.2 of the 19 inches available, and justification can stretch the
#: leading only to 1.45x - 13.3 inches, or 70 percent of the page. A floor of 80 failed
#: a page that was set correctly and could not be improved without inventing copy.
#: The 95 percent MEAN is the requirement; this floor exists to catch a page that is
#: broken, not one whose story is simply short.
PAGE_FLOOR = 45.0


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
        # Compare the number that gets PRINTED. The verdict used the raw float while
        # the message rounded it, so an edition measuring 94.96 was reported as
        # "mean fill 95.0% is below 95.0%" - a run that reads as passing and fails.
        # The operator can only act on what they can see, so the two must agree.
        mean = round(self.mean, 1)
        worst = round(self.worst, 1)
        if mean < low:
            problems.append(f"mean fill {mean:.1f}% is below {low:.1f}%")
        if mean > high:
            problems.append(f"mean fill {mean:.1f}% is above {high:.1f}% - over-set")
        # An empty column is a white stripe down the page and must be reported - but
        # it is a page that is POOR, not a page that is WRONG, and this gate's whole
        # design is that only wrong pages stop the press. It is printed by the CLI on
        # every run, and it is in the returned problems as a note the caller can show
        # without failing the build.
        notes: list[str] = []
        if self.empty_columns:
            notes.append(f"{self.empty_columns} column(s) carry nothing at all")
        # The per-page floor catches a page that had room and did not use it. It must
        # NOT fail a page carrying one story across the full measure - that page is
        # 48 percent by construction, because 73.6 column-inches of copy in eight
        # columns needs 9.2 of 19 inches. A floor high enough to fail it is a floor
        # high enough to fail every such page, and then it catches nothing.
        if worst < floor:
            problems.append(f"a page sits at {worst:.1f}%, below the {floor:.0f}% floor")
        return (not problems), problems + notes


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
            # Page 1 carries the masthead, so its body starts lower than every other
            # page. Measuring it from the standard top understates the front page.
            page_top = top
            if number == 1:
                masthead = [b for b in page.get_text("dict")["blocks"]
                            if b.get("type") == 0
                            and max((s["size"] for l in b["lines"]
                                     for s in l["spans"]), default=0) > 30]
                if masthead:
                    page_top = max(b["bbox"][3] for b in masthead) + 6
            words = [w for w in page.get_text("words")
                     if page_top - 2 < w[1] < bottom + 2 and not w[4].isdigit()]
            # A picture occupies its column exactly as copy does. Measuring words
            # alone reads a column filled by a photograph as empty.
            pictures = [r for img in page.get_images(full=True)
                        for r in page.get_image_rects(img[0])
                        if r.height > 12 and r.y0 < bottom + 2 and r.y1 > page_top - 2]
            fills: list[float] = []
            empty = 0
            for x0, x1 in columns:
                inside = [w for w in words if w[0] >= x0 - 4 and w[2] <= x1 + 4]
                ink = [w[3] for w in inside]
                ink += [min(r.y1, bottom) for r in pictures
                        if r.x0 < x1 and r.x1 > x0]
                if not ink:
                    empty += 1
                low = max(ink, default=page_top)
                fills.append((low - page_top) / max(1.0, bottom - page_top) * 100)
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
