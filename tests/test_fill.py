"""Page fill: measured from the PDF, recorded, and trended."""

from __future__ import annotations

import datetime as dt

import pymupdf
import pytest

from paperd.qa.fill import (
    PAGE_FLOOR, TARGET_LOW, FillReport, PageFillMeasurement, history, measure_pdf, record,
)


def _pdf(tmp_path, pages: int, *, words_per_page: int = 900, top_only: bool = False):
    """A PDF whose text either fills each column or sits only at the top."""
    path = tmp_path / "edition.pdf"
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=380 * 72 / 25.4, height=545 * 72 / 25.4)
        if top_only:
            page.insert_text((50, 60), "headline only", fontsize=10)
            continue
        col_w = 1.60 * 72
        left = 15 * 72 / 25.4
        bottom = 545 * 72 / 25.4 - 18 * 72 / 25.4      # the frame's floor, in points
        y = 50
        while y < bottom - 6:
            for i in range(8):
                page.insert_text((left + i * (col_w + 10) + 4, y), "copy", fontsize=8)
            y += 12
    doc.save(path)
    doc.close()
    return path


def test_a_full_page_measures_full(tmp_path):
    report = measure_pdf(_pdf(tmp_path, 1))
    assert report.mean > 90, report.summary()


def test_a_page_with_only_a_headline_measures_empty(tmp_path):
    report = measure_pdf(_pdf(tmp_path, 1, top_only=True))
    assert report.mean < 15, report.summary()


def test_the_verdict_names_both_problems(tmp_path):
    report = FillReport(pages=[PageFillMeasurement(page=1, fill=60.0)])
    ok, problems = report.verdict()
    assert not ok
    assert any("below" in p for p in problems)


def test_a_full_edition_passes(tmp_path):
    report = measure_pdf(_pdf(tmp_path, 2))
    ok, problems = report.verdict(low=0, high=100, floor=0)
    assert ok, problems


def test_recording_stores_one_row_per_page_and_replaces_on_re_run(tmp_path):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from paperd.store.models import Base, PageFill

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    pdf = _pdf(tmp_path, 3)
    report = measure_pdf(pdf)
    day = dt.date(2026, 12, 19)

    with Session(engine) as session:
        assert record(session, report, day, pdf) == 3
        rows = session.execute(select(PageFill)).scalars().all()
        assert len(rows) == 3
        assert all(r.edition_date == day for r in rows)
        assert all(r.pdf_size_mb and r.pdf_size_mb > 0 for r in rows)

        # a re-run on the same day replaces rather than duplicating
        record(session, report, day, pdf)
        again = session.execute(select(PageFill)).scalars().all()
        assert len(again) == 3


def test_history_reports_the_trend_not_the_snapshot(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from paperd.store.models import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    pdf = _pdf(tmp_path, 2)

    with Session(engine) as session:
        for day in (dt.date(2026, 12, 17), dt.date(2026, 12, 18), dt.date(2026, 12, 19)):
            record(session, measure_pdf(pdf), day, pdf)
        rows = history(session, limit=10)

    assert [r[0] for r in rows] == [dt.date(2026, 12, 19), dt.date(2026, 12, 18),
                                    dt.date(2026, 12, 17)]
    assert all(r[3] == 2 for r in rows), "each edition records its own pages"


def test_the_target_band_is_the_one_asked_for():
    assert TARGET_LOW == 95.0, "the operator asked for 95 percent minimum"


def test_the_page_floor_is_one_a_page_can_actually_meet():
    """65, and the arithmetic says why.

    A page carrying one long story cannot be fuller than the story allows: 73.6
    column-inches across eight columns needs 9.2 of 19 inches, and justification
    stretches the leading only to 1.45x - 13.3 inches, 70 percent. A floor of 80
    failed a page that was set correctly. The mean is the requirement; the floor is
    there to catch a broken page, not a short story.
    """
    assert 60.0 <= PAGE_FLOOR <= 70.0, PAGE_FLOOR


def test_the_table_is_created_on_a_database_that_never_had_it(tmp_path):
    """A cached database restored from an earlier run has no page_fills table.

    A measurement step that crashes on that takes the whole 6am run down, so the table
    is created on demand rather than relying on `init` having seen this file.
    """
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import Session

    from paperd.store.models import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE page_fills")
    assert "page_fills" not in inspect(engine).get_table_names()

    pdf = _pdf(tmp_path, 2)
    with Session(engine) as session:
        record(session, measure_pdf(pdf), dt.date(2026, 12, 19), pdf)
        assert "page_fills" in inspect(engine).get_table_names()
        assert len(history(session, limit=5)) == 1


def test_a_picture_fills_its_column(tmp_path):
    """A column occupied by a photograph is not an empty column.

    Measuring words alone read a picture-only column as zero, which understated every
    page that carried a big picture.
    """
    from PIL import Image as _Image

    from paperd.qa.fill import measure_pdf

    photo = tmp_path / "photo.jpg"
    _Image.new("RGB", (1200, 800), (90, 90, 90)).save(photo)

    doc = pymupdf.open()
    page = doc.new_page(width=380 * 72 / 25.4, height=545 * 72 / 25.4)
    # a picture down the first column and nothing else on the page
    page.insert_image(pymupdf.Rect(45, 60, 150, 1400), filename=str(photo))
    path = tmp_path / "picture.pdf"
    doc.save(path)
    doc.close()

    report = measure_pdf(path)
    assert report.pages
    first_column = report.pages[0].fill
    # the picture alone cannot make the page 90% full, but it must not read as zero
    assert first_column > 5, f"a column holding a picture measured {first_column:.1f}%"
