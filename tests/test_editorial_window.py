"""The paper draws on a window of days, minus what it has already printed.

Only today's stories used to be considered, and a single morning does not produce a
newspaper. Measured on a real run:

    194 sources, 3,298 items seen, 3,031 already stored, 267 new
    267 new articles -> 84 stories -> a paper at 54.8 per cent

Sixteen pages need roughly 150-200 stories. One morning supplies a third of that, and no
amount of layout work invents the rest - which is why the fill sat in the fifties while
every other stage measured honestly.
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from paperd.editorial.build import _load_rows
from paperd.store.models import Article, Base, PlanSlot, Source, Story


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path}/t.db", future=True)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    src = Source(key="s", name="S", url="https://e.invalid/feed", kind="rss", enabled=True)
    s.add(src)
    s.commit()
    s._src = src
    yield s
    s.close()


def _story(session, day: dt.date, n: int) -> int:
    a = Article(source_id=session._src.id, url=f"https://e.invalid/{day}/{n}",
                canonical_url=f"https://e.invalid/{day}/{n}", title=f"T {day} {n}",
                body_text="word " * 400, body_status="fetched", word_count=400,
                char_count=2000, edition_date=day)
    session.add(a)
    session.commit()
    st = Story(edition_date=day, headline=f"H {day} {n}", representative_id=a.id,
               member_count=1, corroboration=1)
    session.add(st)
    session.commit()
    return st.id


def test_a_single_day_window_is_today_only(session):
    today = dt.date(2026, 12, 18)
    _story(session, today, 1)
    _story(session, today - dt.timedelta(days=1), 2)
    rows = _load_rows(session, today, window_days=1)
    assert len(rows) == 1


def test_a_three_day_window_reaches_back(session):
    today = dt.date(2026, 12, 18)
    for i in range(3):
        _story(session, today - dt.timedelta(days=i), i)
    assert len(_load_rows(session, today, window_days=3)) == 3
    # and no further than the window
    _story(session, today - dt.timedelta(days=5), 9)
    assert len(_load_rows(session, today, window_days=3)) == 3


def test_a_story_an_earlier_edition_printed_is_never_offered_again(session):
    """The operator's rule: ignore what was covered yesterday unless it has moved on."""
    today = dt.date(2026, 12, 18)
    yesterday = today - dt.timedelta(days=1)
    printed = _story(session, yesterday, 1)
    fresh = _story(session, yesterday, 2)
    session.add(PlanSlot(edition_date=yesterday, story_id=printed, slot="s1",
                         page=1, target_ci=10.0))
    session.commit()

    rows = _load_rows(session, today, window_days=3)
    ids = {st.id for st, _, _ in rows}
    assert printed not in ids, "a story already carried must not be carried again"
    assert fresh in ids


def test_the_window_never_reaches_into_the_future(session):
    today = dt.date(2026, 12, 18)
    _story(session, today, 1)
    _story(session, today + dt.timedelta(days=2), 2)
    assert len(_load_rows(session, today, window_days=3)) == 1


def test_the_cli_defaults_to_three_days():
    """One day is what starved the paper; three is the smallest window that fills it."""
    import argparse

    import paperd.cli as cli

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    cli.build_parser() if hasattr(cli, "build_parser") else None
    # the flag exists with a default of 3
    src = open("src/paperd/cli.py", encoding="utf-8").read()
    assert '"--window", type=int, default=3' in src


def test_the_edition_build_uses_the_window_too():
    """`paperd editorial --window 3` was wired; `paperd edition` was not.

    The edition is what builds the paper, and it called build_plan() without the window,
    so it fell back to one day. The editorial command showed a healthy pool while the
    actual edition saw a single morning - 88 stories for sixteen pages, and 80.8 per
    cent fill, on a database holding 2,996 stories.
    """
    import pathlib

    src = pathlib.Path("src/paperd/cli.py").read_text(encoding="utf-8")
    # both call sites pass it
    assert src.count("window_days=int(getattr(args, \"window\", 3) or 1)") >= 2, (
        "both `editorial` and `edition` must pass the window")
    # and the edition parser offers the flag
    assert 'edition.add_argument(\n        "--window", type=int, default=3' in src


def test_the_edition_prints_where_the_pool_went():
    """'88 stories' alone says nothing. The histogram says whether the corpus is short."""
    import pathlib

    src = pathlib.Path("src/paperd/cli.py").read_text(encoding="utf-8")
    assert "rejected: " in src and "PlanRejection" in src
