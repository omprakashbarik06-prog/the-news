"""Repairing the bodies an older build cut short.

The extractor capped every JSON-LD article at 1,000 characters. It was fixed, but the
rows it wrote were never replaced: 482 of 1,091 articles in one corpus still held about
154 words of stories that ran to 900.

The repair finds them by their exact signature - a char_count of 1,000 on a fetched body
- and fetches those pages again. It is not the fix; the fix is in the extractor. This is
what makes the existing corpus whole.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from paperd.ingest.refetch import (MIN_GAIN_CHARS, TRUNCATED_CHARS, find_truncated,
                                   refetch)
from paperd.store.models import Article, Base, Source

LONG_BODY = ("The ministry said on Thursday that the scheme would cover fourteen "
             "districts in the eastern region, with the first instalment released in "
             "January and the remainder spread across three financial years. ") * 12


def _page(body: str) -> str:
    ld = json.dumps({"@type": "NewsArticle", "articleBody": body, "headline": "T"})
    return (f'<html><head><script type="application/ld+json">{ld}</script></head>'
            f'<body><p>{body}</p></body></html>')


class _FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text
        self.content = text.encode()
        self.status_code = 200


class _FakeFetcher:
    def __init__(self, html: str) -> None:
        self.html = html
        self.calls = 0

    async def get(self, url, **kwargs):
        self.calls += 1
        return _FakeResponse(self.html)

    async def aclose(self):
        return None


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path}/t.db", future=True)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    yield s
    s.close()


def _article(session, *, chars: int, words: int, url: str = "https://example.invalid/a"):
    src = session.query(Source).first()
    if src is None:
        src = Source(key="test", name="Test", url="https://example.invalid/feed",
                     kind="rss", enabled=True)
        session.add(src)
        session.commit()
    a = Article(source_id=src.id, url=url, canonical_url=url, title="A story",
                body_text="x" * chars,
                body_status="fetched", extraction="jsonld", word_count=words,
                char_count=chars)
    session.add(a)
    session.commit()
    return a


def test_only_the_exact_signature_is_selected(session):
    capped = _article(session, chars=TRUNCATED_CHARS, words=154, url="https://e.invalid/1")
    short = _article(session, chars=997, words=150, url="https://e.invalid/2")
    found = find_truncated(session)
    assert [a.id for a in found] == [capped.id], "997 is a real ending, not a cut"
    assert short.id not in [a.id for a in found]


def test_a_truncated_body_is_replaced_with_the_whole_one(session):
    a = _article(session, chars=TRUNCATED_CHARS, words=154)
    report = asyncio.run(refetch(session, fetcher=_FakeFetcher(_page(LONG_BODY))))

    assert report.improved == 1
    assert report.words_recovered > 0
    session.refresh(a)
    assert len(a.body_text) > TRUNCATED_CHARS + MIN_GAIN_CHARS
    assert a.char_count == len(a.body_text)
    assert a.word_count > 154


def test_a_page_that_really_ends_at_a_thousand_is_left_alone(session):
    """Re-fetching must not churn a row that was never cut."""
    a = _article(session, chars=TRUNCATED_CHARS, words=154)
    short = "word " * 190                      # genuinely short, about 950 chars
    report = asyncio.run(refetch(session, fetcher=_FakeFetcher(_page(short.strip()))))

    assert report.unchanged == 1
    assert report.improved == 0
    session.refresh(a)
    assert a.char_count == TRUNCATED_CHARS


def test_a_dry_run_fetches_nothing(session):
    _article(session, chars=TRUNCATED_CHARS, words=154)
    fetcher = _FakeFetcher(_page(LONG_BODY))
    report = asyncio.run(refetch(session, dry_run=True, fetcher=fetcher))
    assert report.found == 1
    assert report.attempted == 0
    assert fetcher.calls == 0
