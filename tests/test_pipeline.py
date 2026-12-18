"""End-to-end pipeline test: real code path, fake transport, real database.

Covers the things that break in production: a feed that answers 304, a body
page that is fetched and cleaned, a newsletter that carries its own body, a
syndicated copy that must be flagged, and a re-run that must insert nothing.
"""

from __future__ import annotations

import datetime as dt

import httpx
import pytest
from sqlalchemy import func, select

from paperd.store.models import Article, DuplicateCandidate, FeedState, IngestRun, Source
from paperd.store.db import session_scope
from paperd.ingest.pipeline import IngestPipeline
from paperd.settings import Settings

from .conftest import make_fetcher

# A wire story re-headed by a second outlet: same headline, different URL, and
# no body - exactly what an aggregator hands you.
SYNDICATED_TITLE = "Naveen Patnaik demands public of CWC report on Mahanadi water sharing (updated)"
SYNDICATED_FEED = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Wire copy</title>
<item>
  <title>{SYNDICATED_TITLE}</title>
  <link>https://other-outlet.example/story/mahanadi-cwc</link>
  <pubDate>Thu, 17 Dec 2026 21:10:00 GMT</pubDate>
  <description>Syndicated copy of the same story.</description>
</item>
</channel></rss>"""


def _handler(read_fixture):
    state = {"feed_etag": None, "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        state["requests"].append(url)

        if url.endswith("/feed") and "substack" in url:
            return httpx.Response(200, text=read_fixture("substack.xml"), headers={"etag": '"sub-1"'})

        if "odisha/feeder/default.rss" in url:
            # Second run of the same source answers 304, like a real CMS.
            if request.headers.get("if-none-match") == '"hindu-1"':
                return httpx.Response(304)
            return httpx.Response(200, text=read_fixture("hindu.rss.xml"), headers={"etag": '"hindu-1"'})

        if url.startswith("https://other-outlet.example/feed"):
            return httpx.Response(200, text=SYNDICATED_FEED)

        if url.startswith("https://www.thehindu.com/"):
            return httpx.Response(200, text=read_fixture("article.html"))

        return httpx.Response(404, text="not found")

    return handler, state


@pytest.mark.asyncio
async def test_full_run_extracts_dedupes_and_records(db_url, read_fixture, hindu_source, substack_source):
    handler, state = _handler(read_fixture)
    fetcher, settings = make_fetcher(handler)

    syndicated = hindu_source.__class__(
        key="other-outlet", name="Other Outlet", kind="rss",
        url="https://other-outlet.example/feed", section="national", weight=0.8,
    )

    with session_scope(db_url) as session:
        pipeline = IngestPipeline(session, fetcher=fetcher, settings=settings)
        report = await pipeline.run([hindu_source, substack_source, syndicated])

    assert report.status == "ok", report.per_source
    assert report.sources_total == 3
    assert report.items_seen == 5  # 2 hindu + 2 substack + 1 syndicated
    assert report.articles_new == 4  # syndicated copy is flagged, not counted as new
    assert report.duplicates_skipped == 1
    assert report.bodies_fetched == 2  # only the two Hindu pages needed a fetch

    with session_scope(db_url) as session:
        articles = session.scalars(select(Article).order_by(Article.id)).all()
        assert len(articles) == 5

        hindu_items = [a for a in articles if a.url.startswith("https://www.thehindu.com/")]
        assert len(hindu_items) == 2
        for article in hindu_items:
            assert article.body_status == "fetched"
            assert article.word_count > 80
            assert article.section == "odisha"
            assert "About the Author" not in (article.body_text or "")
            assert article.author  # taken from the page metadata
            assert article.image_url
            assert article.content_hash and article.simhash

        newsletter = [a for a in articles if a.url.startswith("https://example.substack.com/")]
        assert len(newsletter) == 2
        first = newsletter[0]
        assert first.body_status == "feed"
        assert "politically untouchable" in (first.body_text or "")
        assert "Subscribe now" not in (first.body_text or "")
        assert first.section == "opinion"

        duplicate = session.scalars(
            select(Article).where(Article.duplicate_of_id.is_not(None))
        ).all()
        assert len(duplicate) == 1
        assert duplicate[0].url.startswith("https://other-outlet.example/")
        assert duplicate[0].duplicate_of_id in {a.id for a in hindu_items}

        candidates = session.scalars(select(DuplicateCandidate)).all()
        assert len(candidates) == 1

        # Feed state captured the validators for the next run.
        states = {s.source_id: s for s in session.scalars(select(FeedState)).all()}
        assert len(states) == 3
        assert any(s.etag == '"hindu-1"' for s in states.values())
        assert any(s.etag == '"sub-1"' for s in states.values())

        runs = session.scalars(select(IngestRun)).all()
        assert len(runs) == 1
        assert runs[0].status == "ok"
        assert runs[0].per_source["test-hindu"]["new"] == 2


@pytest.mark.asyncio
async def test_second_run_inserts_nothing(db_url, read_fixture, hindu_source, substack_source):
    handler, _ = _handler(read_fixture)
    fetcher, settings = make_fetcher(handler)

    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings).run(
            [hindu_source, substack_source]
        )

    with session_scope(db_url) as session:
        second = await IngestPipeline(session, fetcher=fetcher, settings=settings).run(
            [hindu_source, substack_source]
        )

    assert second.articles_new == 0
    # Hindu answered 304 (conditional GET honoured), substack re-served and was
    # de-duplicated by canonical URL.
    statuses = {r.source_key: r.status for r in second.per_source}
    assert statuses["test-hindu"] == "not_modified"
    assert second.duplicates_skipped == 2

    with session_scope(db_url) as session:
        assert session.scalar(select(func.count()).select_from(Article)) == 4


@pytest.mark.asyncio
async def test_failed_source_does_not_stop_the_run(db_url, read_fixture, hindu_source):
    def handler(request: httpx.Request) -> httpx.Response:
        if "broken.example" in str(request.url):
            return httpx.Response(500, text="boom")
        if str(request.url).startswith("https://www.thehindu.com/"):
            return httpx.Response(200, text=read_fixture("article.html"))
        return httpx.Response(200, text="<rss version='2.0'><channel><title>x</title></channel></rss>")

    fetcher, settings = make_fetcher(handler)
    broken = hindu_source.__class__(
        key="broken", name="Broken", kind="rss", url="https://broken.example/feed", section="national"
    )
    empty = hindu_source.__class__(
        key="empty", name="Empty", kind="rss", url="https://empty.example/feed", section="national"
    )

    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings).run([broken, empty])

    assert report.status == "partial"  # one source failed, the other still ran
    assert report.sources_failed == 1
    failure = [r for r in report.per_source if r.source_key == "broken"][0]
    assert failure.errors and "500" in failure.errors[0]

    with session_scope(db_url) as session:
        state = session.scalars(
            select(FeedState).join(Source).where(Source.key == "broken")
        ).one_or_none()
        assert state is not None
        assert state.last_error and "500" in state.last_error
        assert state.consecutive_failures == 1


@pytest.mark.asyncio
async def test_dry_run_writes_nothing(db_url, read_fixture, hindu_source):
    handler, _ = _handler(read_fixture)
    fetcher, settings = make_fetcher(handler)

    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings, dry_run=True).run(
            [hindu_source]
        )

    assert report.articles_new == 2
    assert report.run_id is None
    with session_scope(db_url) as session:
        assert session.scalar(select(func.count()).select_from(Article)) == 0
        assert session.scalar(select(func.count()).select_from(IngestRun)) == 0


@pytest.mark.asyncio
async def test_since_filter_skips_old_items(db_url, read_fixture, hindu_source):
    handler, _ = _handler(read_fixture)
    fetcher, settings = make_fetcher(handler)

    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings).run(
            [hindu_source], since=future
        )
    assert report.items_seen == 0
    assert report.articles_new == 0


@pytest.mark.asyncio
async def test_future_dates_are_clamped(db_url):
    feed = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Story from the future</title><link>https://example.in/future</link>
    <pubDate>Mon, 01 Jan 2035 00:00:00 GMT</pubDate><description>text</description></item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "example.in/feed" in str(request.url):
            return httpx.Response(200, text=feed)
        return httpx.Response(404)

    fetcher, settings = make_fetcher(handler)
    source = SourceSpecFactory("future-feed", "https://example.in/feed")

    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([source])

    with session_scope(db_url) as session:
        article = session.scalars(select(Article)).one()
        # SQLite stores naive UTC; normalise before comparing.
        published = article.published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=dt.timezone.utc)
        assert published <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1)


def SourceSpecFactory(key: str, url: str):
    from paperd.contracts import SourceSpec

    return SourceSpec(key=key, name=key, kind="rss", url=url, section="national")


@pytest.mark.asyncio
async def test_paywalled_source_never_fetches_the_page(db_url):
    """A premium feed is dek-only: no page request, body_status=skipped.

    Economist / WSJ / FT answer a page request with a paywall stub, so the
    pipeline must not spend a request on it (options.fetch_body: false).
    """
    feed = """<?xml version="1.0"?><rss version="2.0"><channel><title>Leaders</title>
    <item><title>How to pay for India's energy transition</title>
    <link>https://www.economist.com/leaders/2026/12/17/energy-transition</link>
    <pubDate>Thu, 17 Dec 2026 20:00:00 GMT</pubDate>
    <description>A one-line summary, never the article.</description></item>
    </channel></rss>"""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if "leaders/rss.xml" in str(request.url):
            return httpx.Response(200, text=feed)
        if str(request.url).endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, text="<html><body><p>Subscribe to continue</p></body></html>")

    fetcher, settings = make_fetcher(handler)
    premium = hindu_source_for(
        "economist-leaders",
        "https://www.economist.com/leaders/rss.xml",
        section="editorial",
        options={"fetch_body": False},
    )

    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings).run([premium])

    assert report.articles_new == 1
    assert report.bodies_fetched == 0
    # Only the feed itself: no robots check on a syndication endpoint, and never
    # the article page of a paywalled source.
    assert any("leaders/rss.xml" in url for url in requested)
    assert not any("/leaders/2026/12/17/" in url for url in requested)
    assert not any(url.endswith("/robots.txt") for url in requested)

    with session_scope(db_url) as session:
        article = session.scalars(select(Article)).one()
        assert article.body_status == "skipped"
        assert article.section == "editorial"
        assert "energy transition" in article.title
        assert "Subscribe to continue" not in (article.body_text or "")


def hindu_source_for(key: str, url: str, **kwargs):
    from paperd.contracts import SourceSpec

    return SourceSpec(key=key, name=key, kind="rss", url=url, **kwargs)
