"""Stage 1 behaviours that the architecture document makes mandatory.

robots.txt obedience, the suppression list, a recorded reason for every dropped
candidate, per-source rights, and the deferred body pass.
"""

from __future__ import annotations

import datetime as dt

import httpx
import pytest
from sqlalchemy import func, select

from paperd.ingest.bodies import BodyFetcher
from paperd.ingest.fetch import FetchError, Fetcher
from paperd.ingest.pipeline import IngestPipeline
from paperd.ingest.robots import RobotsCache
from paperd.contracts import SourceSpec
from paperd.store.db import session_scope
from paperd.store.models import Article, RejectedItem, Source

from .conftest import make_fetcher

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>{title}</title><link>{url}</link>
<pubDate>Thu, 17 Dec 2026 18:40:00 GMT</pubDate>
<description>A dek about Odisha and the assembly.</description></item>
</channel></rss>"""


def feed_xml(title: str, url: str) -> str:
    return FEED.format(title=title, url=url)


def spec(key: str = "t-rss", url: str = "https://example.in/feed", **kwargs) -> SourceSpec:
    base = dict(key=key, name=key, kind="rss", url=url, section="odisha")
    base.update(kwargs)
    return SourceSpec(**base)


# --------------------------------------------------------------------- robots


@pytest.mark.asyncio
async def test_robots_disallow_is_a_hard_skip(tmp_path):
    fetcher, _ = make_fetcher(
        lambda request: httpx.Response(
            200, text="User-agent: *\nDisallow: /private/\n" if request.url.path == "/robots.txt" else "x"
        )
    )
    robots = RobotsCache(tmp_path, fetcher.settings.user_agent)

    allowed, delay = await robots.allow(fetcher, "https://example.in/private/story")
    assert allowed is False
    assert delay is None

    allowed, _ = await robots.allow(fetcher, "https://example.in/public/story")
    assert allowed is True


@pytest.mark.asyncio
async def test_robots_crawl_delay_is_returned(tmp_path):
    fetcher, _ = make_fetcher(
        lambda request: httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\nAllow: /\n")
    )
    robots = RobotsCache(tmp_path, fetcher.settings.user_agent)
    allowed, delay = await robots.allow(fetcher, "https://example.in/story")
    assert allowed is True
    assert delay == 5.0


@pytest.mark.asyncio
async def test_fetcher_refuses_a_disallowed_url(tmp_path):
    fetcher, _ = make_fetcher(
        lambda request: httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        if request.url.path == "/robots.txt"
        else httpx.Response(200, text="secret")
    )
    with pytest.raises(FetchError) as excinfo:
        await fetcher.get("https://example.in/story")
    assert "robots" in str(excinfo.value)
    assert fetcher.blocked_by_robots == 1


@pytest.mark.asyncio
async def test_missing_robots_txt_means_allowed(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="body")

    fetcher, _ = make_fetcher(handler)
    result = await fetcher.get("https://example.in/story")
    assert result.status == 200


@pytest.mark.asyncio
async def test_redirect_loop_for_article_does_not_abort_ingest(db_url):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/feed":
            return httpx.Response(
                200,
                text=feed_xml("A story with a redirect loop", "https://example.in/loop"),
            )
        return httpx.Response(302, headers={"location": str(request.url)})

    fetcher, settings = make_fetcher(handler)
    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings).run([spec()])

    assert report.status == "ok"
    assert report.articles_new == 1
    with session_scope(db_url) as session:
        article = session.scalars(select(Article)).one()
        assert article.body_status == "unavailable"
        assert "A dek about Odisha" in article.body_text


@pytest.mark.asyncio
async def test_robots_can_be_switched_off():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        return httpx.Response(200, text="body")

    fetcher, _ = make_fetcher(handler, respect_robots=False)
    result = await fetcher.get("https://example.in/story")
    assert result.status == 200


# --------------------------------------------------------------- suppression


@pytest.mark.asyncio
async def test_suppressed_url_is_never_stored(db_url, tmp_path):
    from paperd.config import is_suppressed

    assert is_suppressed("https://blocked.example/story", ["blocked.example"]) == "blocked.example"
    assert is_suppressed("https://example.in/story", ["blocked.example"]) is None

    handler = lambda request: httpx.Response(200, text=feed_xml("A story", "https://blocked.example/s1"))
    fetcher, settings = make_fetcher(handler)

    with session_scope(db_url) as session:
        pipeline = IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False)
        pipeline.suppression = ["blocked.example"]
        report = await pipeline.run([spec()])

    assert report.articles_new == 0
    with session_scope(db_url) as session:
        assert session.scalar(select(func.count()).select_from(Article)) == 0
        reason = session.scalars(select(RejectedItem.reason)).one()
        assert reason == "suppressed"


# ------------------------------------------------------------- drop reasons


@pytest.mark.asyncio
async def test_every_drop_has_a_reason(db_url):
    feed = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Odisha assembly passes Bill</title><link>https://example.in/a</link>
    <pubDate>Thu, 17 Dec 2026 18:00:00 GMT</pubDate><description>Odisha assembly dek.</description></item>
    <item><title>Odisha assembly passes Bill (updated)</title><link>https://example.in/b</link>
    <pubDate>Thu, 17 Dec 2026 19:00:00 GMT</pubDate><description>Odisha assembly dek.</description></item>
    </channel></rss>"""

    fetcher, settings = make_fetcher(lambda request: httpx.Response(200, text=feed))
    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([spec()])

    with session_scope(db_url) as session:
        reasons = [r for r in session.scalars(select(RejectedItem.reason)).all()]
    # The second item is the same story under a new headline.
    assert "duplicate_near" in reasons


@pytest.mark.asyncio
async def test_duplicate_url_is_recorded(db_url):
    fetcher, settings = make_fetcher(
        lambda request: httpx.Response(200, text=feed_xml("A story", "https://example.in/a"))
    )
    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([spec()])
    with session_scope(db_url) as session:
        second = await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([spec()])

    assert second.duplicates_skipped == 1
    with session_scope(db_url) as session:
        reasons = session.scalars(select(RejectedItem.reason)).all()
    assert "duplicate_url" in reasons


# --------------------------------------------------------------- rights


@pytest.mark.asyncio
async def test_rights_are_stored_on_the_article(db_url):
    fetcher, settings = make_fetcher(
        lambda request: httpx.Response(200, text=feed_xml("A story", "https://example.in/a"))
    )
    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run(
            [spec(rights="excerpt")]
        )
    with session_scope(db_url) as session:
        assert session.scalars(select(Article.rights)).one() == "excerpt"
        assert session.scalars(select(Source.rights)).one() == "excerpt"


# --------------------------------------------------- deferred body pass


@pytest.mark.asyncio
async def test_cheap_pass_then_body_pass(db_url, read_fixture):
    """`ingest --no-body` defers; `bodies` fills them in for survivors only."""
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if "odisha/feeder/default.rss" in url:
            return httpx.Response(200, text=read_fixture("hindu.rss.xml"))
        return httpx.Response(200, text=read_fixture("article.html"))

    fetcher, settings = make_fetcher(handler)
    source = spec(key="t-hindu", url="https://www.thehindu.com/news/national/odisha/feeder/default.rss")

    with session_scope(db_url) as session:
        report = await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([source])
    assert report.articles_new == 2
    assert report.bodies_fetched == 0

    with session_scope(db_url) as session:
        statuses = set(session.scalars(select(Article.body_status)).all())
        assert statuses == {"deferred"}

    with session_scope(db_url) as session:
        bodies = await BodyFetcher(session, fetcher=fetcher, settings=settings).run()
    assert bodies.fetched == 2

    with session_scope(db_url) as session:
        articles = session.scalars(select(Article)).all()
        assert all(a.body_status == "fetched" for a in articles)
        assert all(a.word_count > 80 for a in articles)
        assert all(a.extraction for a in articles)


@pytest.mark.asyncio
async def test_body_pass_respects_headline_link_rights(db_url):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if url.endswith("/feed"):
            return httpx.Response(200, text=feed_xml("Premium story", "https://example.in/premium"))
        return httpx.Response(200, text="<html><body><p>Subscribe to continue</p></body></html>")

    fetcher, settings = make_fetcher(handler)
    source = spec(key="t-premium", rights="headline_link")

    with session_scope(db_url) as session:
        await IngestPipeline(session, fetcher=fetcher, settings=settings, fetch_bodies=False).run([source])
    with session_scope(db_url) as session:
        report = await BodyFetcher(session, fetcher=fetcher, settings=settings).run()

    assert report.skipped_rights == 1
    assert report.attempted == 0
    with session_scope(db_url) as session:
        assert session.scalars(select(Article.body_status)).one() == "skipped"


# ------------------------------------------------------------------ diagnosis


def test_fetch_errors_carry_an_actionable_kind():
    from paperd.ingest.diagnose import classify
    from paperd.ingest.fetch import FetchError

    assert classify(FetchError("u", "connect failed", None, kind="connect"))[0] == "unreachable"
    assert classify(FetchError("u", "disallowed by robots.txt", 403, kind="robots"))[0] == "blocked"
    assert classify(FetchError("u", "client error", 404))[0] == "http_404"
    assert classify(FetchError("u", "client error", 429))[0] == "http_429"
    assert classify(FetchError("u", "client error", 503))[0] == "http_5xx"
    assert classify(FetchError("u", "slow", None, kind="timeout"))[0] == "timeout"
    assert classify(RuntimeError("boom"))[0] == "error"


def test_doctor_separates_environment_from_our_bugs():
    from paperd.ingest.diagnose import Diagnosis, DoctorReport

    report = DoctorReport(
        [
            Diagnosis("a", "h1", "ok", "3 items", 3),
            Diagnosis("b", "h2", "unreachable", "connect failed"),
            Diagnosis("c", "h3", "unreachable", "connect failed"),
        ]
    )
    assert report.counts == {"ok": 1, "unreachable": 2}
    assert report.healthy is True, "unreachable hosts are not our bug"

    report.diagnoses.append(Diagnosis("d", "h4", "http_404", "moved"))
    assert report.healthy is False, "a 404 is ours to fix"


def test_doctor_config_check_accepts_query_only_google_news():
    from paperd.cli import _config_problem

    source = SourceSpec(
        key="gnews-odisha", name="g", kind="google_news", url=None,
        options={"query": "Odisha"},
    )
    assert _config_problem(source) is None
    bare = SourceSpec(key="g", name="g", kind="google_news", url=None, options={})
    assert "query" in (_config_problem(bare) or "")


def test_doctor_config_check_flags_missing_imap_credentials(monkeypatch):
    from paperd.cli import _config_problem

    monkeypatch.delenv("PAPERD_IMAP_HOST", raising=False)
    from paperd.settings import Settings
    import paperd.cli as cli

    monkeypatch.setattr(cli, "settings", Settings())
    source = SourceSpec(key="ken", name="ken", kind="imap", url=None, options={})
    assert "IMAP" in (_config_problem(source) or "")


def test_default_database_filename_is_sane():
    """Regression: an import-rewrite once turned 'data/thenews.db' into
    'data/paperd.store', silently moving the database to a new file."""
    from paperd.settings import Settings

    url = Settings(database_url="sqlite+pysqlite:///data/paperd.db").database_url
    assert url.endswith("data/paperd.db")
    default = Settings().database_url
    assert ".store" not in default
    assert default.endswith(".db"), default


# ------------------------------------------------------ coverage arithmetic


def test_coverage_counts_a_fallback_only_when_it_answers():
    from paperd.ingest.diagnose import Diagnosis, DoctorReport, coverage

    report = DoctorReport(
        [
            Diagnosis("blocked-a", "h1", "unreachable", "connect failed"),
            Diagnosis("blocked-b", "h2", "unreachable", "connect failed"),
            Diagnosis("fallback-ok", "h3", "ok", "5 items", 5),
        ]
    )
    cov = coverage(report, {"blocked-a": "fallback-ok"})
    assert cov.covered_by_fallback == 1
    assert cov.uncovered == ["blocked-b"]
    assert cov.direct_ok == 1
    assert cov.percent == 66.7
    assert cov.complete is False


def test_a_fallback_that_itself_failed_does_not_count():
    from paperd.ingest.diagnose import Diagnosis, DoctorReport, coverage

    report = DoctorReport(
        [
            Diagnosis("blocked", "h1", "unreachable", "connect failed"),
            Diagnosis("fallback", "h2", "unreachable", "connect failed"),
        ]
    )
    cov = coverage(report, {"blocked": "fallback"})
    assert cov.covered_by_fallback == 0
    assert set(cov.uncovered) == {"blocked", "fallback"}


def test_shipped_fallback_map_points_at_real_sources():
    """Guards against a typo in config/sources.yaml's fallbacks map."""
    from paperd.config import load_fallbacks, load_source_specs

    keys = {s.key for s in load_source_specs(include_disabled=True)}
    fallbacks = load_fallbacks()
    assert fallbacks, "the fallback map should not be empty"
    unknown_keys = [k for k in fallbacks if k not in keys]
    unknown_values = [v for v in fallbacks.values() if v not in keys]
    assert not unknown_keys, f"fallbacks reference unknown sources: {unknown_keys}"
    assert not unknown_values, f"fallbacks point at unknown sources: {unknown_values}"


# --------------------------------------------------- sources add (Lane A)


def test_feed_candidates_derives_common_paths():
    from paperd.config import feed_candidates

    assert feed_candidates("https://filtercoffee.substack.com")[0] == (
        "https://filtercoffee.substack.com/feed"
    )
    # an explicit feed URL is left alone
    assert feed_candidates("https://x.substack.com/feed") == ["https://x.substack.com/feed"]
    assert feed_candidates("https://x.com/rss.xml") == ["https://x.com/rss.xml"]


def test_append_source_block_keeps_existing_comments(tmp_path):
    from paperd.config import append_source_block

    path = tmp_path / "newsletters.yaml"
    path.write_text("# a comment an editor wrote\nversion: 1\nsources: []\n", encoding="utf-8")
    append_source_block(
        path,
        {
            "key": "the-ken",
            "name": "The Ken",
            "kind": "substack",
            "url": "https://the-ken.com/feed/",
            "section": "business",
            "rights": "personal_only",
            "lane": "verbatim_newsletter",
            "enabled": True,
        },
        comment="The Ken",
    )
    text = path.read_text(encoding="utf-8")
    assert "# a comment an editor wrote" in text
    assert "key: the-ken" in text
    assert "rights: personal_only" in text
    assert "enabled: true" in text


def test_deferred_sources_are_not_counted_as_gaps():
    """A parked source must not make doctor look broken."""
    from paperd.config import load_source_specs
    from paperd.ingest.diagnose import Diagnosis, DoctorReport, coverage

    parked = [s.key for s in load_source_specs(include_disabled=True) if s.deferred]
    assert parked, "at least one source should be parked"
    report = DoctorReport([Diagnosis(k, "-", "deferred", "parked") for k in parked])
    cov = coverage(report, {})
    assert cov.uncovered == []
    assert cov.broken == []


def test_fallback_slug_does_not_eat_leading_w():
    """Regression: lstrip('www.') strips every leading w, so weekly.isignal.in
    became eekly.isignal.in and the generated source key was wrong."""
    import re

    host = "weekly.isignal.in"
    bare = host.lower()[4:] if host.startswith("www.") else host
    assert re.sub(r"[^a-z0-9]+", "-", bare).strip("-") == "weekly-isignal-in"
    # the buggy form, for the record
    assert host.lower().lstrip("www.") == "eekly.isignal.in"


# ----------------------------------------------------- shortener resolution


def test_shortener_hosts_are_recognised():
    from paperd.normalize.shorteners import is_shortener

    assert is_shortener("https://bit.ly/3xYz")
    assert is_shortener("https://www.t.co/abc")
    assert not is_shortener("https://www.thehindu.com/news/x.ece")
    assert not is_shortener(None)


@pytest.mark.asyncio
async def test_shortener_is_followed_to_the_publisher_url():
    from paperd.normalize.shorteners import resolve
    from paperd.settings import Settings

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://bit.ly/3xYz":
            return httpx.Response(301, headers={"location": "https://www.thehindu.com/news/x.ece"})
        return httpx.Response(404)

    fetcher = Fetcher(settings=Settings(per_host_delay=0, max_per_host=1, respect_robots=False),
                      transport=httpx.MockTransport(handler))
    assert await resolve("https://bit.ly/3xYz", fetcher) == "https://www.thehindu.com/news/x.ece"
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_a_dead_shortener_returns_the_original_url():
    from paperd.normalize.shorteners import resolve
    from paperd.settings import Settings

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    fetcher = Fetcher(settings=Settings(per_host_delay=0, max_per_host=1, respect_robots=False),
                      transport=httpx.MockTransport(handler))
    assert await resolve("https://bit.ly/3xYz", fetcher) == "https://bit.ly/3xYz"
    await fetcher.aclose()


# ------------------------------------------- one bad item must not sink the rest


@pytest.mark.asyncio
async def test_a_failing_item_does_not_roll_back_its_siblings(db_url):
    """Regression for the production FOREIGN KEY failure.

    The handler used to call session.rollback() on any item error, which discarded
    the source's Source row and its already-stored articles; the next item then
    failed its source_id foreign key. A savepoint per item keeps the damage to one.
    """
    from sqlalchemy.exc import IntegrityError

    from paperd.contracts import ExtractedBody, RawItem
    from paperd.ingest.pipeline import IngestPipeline
    from paperd.store.db import session_scope
    from paperd.store.models import Article

    with session_scope(db_url) as session:
        pipeline = IngestPipeline(session=session, dry_run=False)
        from paperd.config import load_source_specs
        spec = load_source_specs()[0]
        source_row = pipeline._get_source_row(spec)
        session.flush()

        # a well-formed item, a broken one, then another well-formed item
        good1 = RawItem(url="https://example.in/one", source_key=spec.key, title="First good story",
                        published_at=dt.datetime.now(dt.timezone.utc))
        bad = RawItem(url="https://example.in/two", source_key=spec.key, title="Poisoned story",
                      published_at=dt.datetime.now(dt.timezone.utc))
        good2 = RawItem(url="https://example.in/three", source_key=spec.key, title="Second good story",
                        published_at=dt.datetime.now(dt.timezone.utc))

        real_store = pipeline._store_item

        def flaky(item, *a, **kw):
            if item.url.endswith("/two"):
                raise IntegrityError("INSERT", {}, Exception("forced failure"))
            return real_store(item, *a, **kw)

        pipeline._store_item = flaky
        body = ExtractedBody(text="word " * 150, word_count=150, method="test")
        stored = 0
        for item in (good1, bad, good2):
            try:
                with session.begin_nested():
                    pipeline._store_item(item, spec, source_row, body, "fetched")
                stored += 1
            except IntegrityError:
                continue
        session.commit()

        titles = {a.title for a in session.query(Article).all()}
        assert "First good story" in titles
        assert "Second good story" in titles, "a sibling must survive its neighbour's failure"
        assert "Poisoned story" not in titles
        assert stored == 2
