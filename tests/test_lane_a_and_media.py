"""Lane A (your own newsletters), media storage, edition dating and the
personal-edition guard.

The theme: content you already pay for comes in through your own mailbox or your
own cookie, it is labelled ``personal_only``, and the export refuses to let it
leave the building unless you explicitly say it is a personal edition.
"""

from __future__ import annotations

import datetime as dt
import io
import os

import httpx
import pytest
from sqlalchemy import select

from paperd.config import _authority
from paperd.contracts import SourceSpec
from paperd.export import PersonalEditionRequired, assert_exportable, collect_records
from paperd.ingest.adapters.authed_web import (
    AuthedWebAdapter,
    assert_personal,
    resolve_cookie,
)
from paperd.ingest.adapters.imap_newsletter import parse_message, synthetic_url
from paperd.ingest.media import MediaStore
from paperd.ingest.pipeline import edition_date_for
from paperd.store.db import session_scope
from paperd.store.models import Article

from .conftest import make_fetcher

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

NEWSLETTER_EML = b"""From: The Ken <hello@the-ken.com>
To: reader@example.in
Subject: =?utf-8?q?The_factory_that_bet_on_one_customer?=
Date: Thu, 17 Dec 2026 06:30:00 +0530
Message-ID: <ken-2026-12-17-001@the-ken.com>
MIME-Version: 1.0
Content-Type: text/html; charset="utf-8"

<html><body>
<p>On a Tuesday morning in Hosur, a plant manager walked the floor and counted
the machines that were idle. Nine of fourteen.</p>
<p>The order book had not changed. What changed was the customer.</p>
<p><a href="https://the-ken.com/story/factory-bet">Read on the web</a></p>
<p>You are receiving this because you subscribed. Unsubscribe any time.</p>
<p>On Tue, 16 Dec 2026 at 09:00, someone wrote:</p>
<blockquote>This is the quoted thread that must not be printed.</blockquote>
</body></html>
"""


def imap_source(**kwargs) -> SourceSpec:
    base = dict(
        key="the-ken",
        name="The Ken",
        kind="imap",
        url=None,
        publisher="The Ken",
        section="business",
        rights="personal_only",
        lane="verbatim_newsletter",
        preserve_body=True,
        options={"mailbox": "INBOX", "sender": "the-ken.com", "personal_use": True},
    )
    base.update(kwargs)
    return SourceSpec(**base)


# ------------------------------------------------------------------ Lane A


def test_newsletter_message_parses_into_an_item():
    item = parse_message(NEWSLETTER_EML, imap_source())
    assert item is not None
    assert item.title == "The factory that bet on one customer"
    assert item.guid == "ken-2026-12-17-001@the-ken.com"
    assert item.published_at == dt.datetime(2026, 12, 17, 6, 30, tzinfo=IST)
    assert item.url == "https://the-ken.com/story/factory-bet"
    assert item.extra["lane"] == "verbatim_newsletter"
    assert item.extra["mail_from"].startswith("The Ken")


def test_quoted_reply_and_unsubscribe_are_cut():
    item = parse_message(NEWSLETTER_EML, imap_source())
    assert "quoted thread" not in item.content_html
    assert "Nine of fourteen" in item.content_html


def test_message_without_html_or_subject_is_skipped():
    empty = b"From: x@y.z\nSubject: \n\n"
    assert parse_message(empty, imap_source()) is None


def test_synthetic_url_is_stable_and_http():
    a = synthetic_url("abc@x", "news@the-ken.com")
    b = synthetic_url("abc@x", "news@the-ken.com")
    assert a == b
    assert a.startswith("https://the-ken.com/newsletter/")


# ------------------------------------------------------- authed_web fallback


def test_authed_source_must_declare_personal_only():
    with pytest.raises(ValueError, match="personal_only"):
        assert_personal(imap_source(kind="authed_web", rights="excerpt"))


def test_authed_source_must_declare_personal_use():
    source = imap_source(kind="authed_web", options={"cookie_env": "X"})
    with pytest.raises(ValueError, match="personal_use"):
        assert_personal(source)


def test_authed_source_passes_both_gates():
    assert_personal(imap_source(kind="authed_web"))  # does not raise


def test_cookie_comes_from_env_not_config(monkeypatch):
    monkeypatch.setenv("PAPERD_COOKIE_THEKEN", "session=abc123")
    source = imap_source(kind="authed_web", options={"cookie_env": "PAPERD_COOKIE_THEKEN"})
    assert resolve_cookie(source) == "session=abc123"


def test_cookie_file_fallback(tmp_path):
    cookie_file = tmp_path / "ken.cookies"
    cookie_file.write_text("session=fromfile", encoding="utf-8")
    source = imap_source(kind="authed_web", options={"cookie_file": str(cookie_file)})
    assert resolve_cookie(source) == "session=fromfile"


@pytest.mark.asyncio
async def test_authed_web_returns_the_extracted_body(read_fixture):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("cookie") == "session=abc"
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, text=read_fixture("article.html"))

    fetcher, _ = make_fetcher(handler)
    source = imap_source(
        kind="authed_web",
        url="https://the-ken.com/story/paid",
        options={"cookie_env": "PAPERD_COOKIE_THEKEN", "personal_use": True},
    )
    os.environ["PAPERD_COOKIE_THEKEN"] = "session=abc"
    result = await AuthedWebAdapter().items(source, fetcher)

    assert len(result.items) == 1
    item = result.items[0]
    assert item.extra["authed"] is True
    assert "digital land records" in item.extra["body_text"]
    assert item.extra["body_words"] > 50


# ------------------------------------------------------------------- media


def _png(width: int, height: int) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_media_is_downloaded_measured_and_localised(tmp_path):
    big = _png(1200, 800)
    chart = _png(1600, 600)
    pixel = _png(1, 1)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if "lead.jpg" in url:
            return httpx.Response(200, content=big, headers={"content-type": "image/png"})
        if "chart.png" in url:
            return httpx.Response(200, content=chart, headers={"content-type": "image/png"})
        return httpx.Response(200, content=pixel, headers={"content-type": "image/png"})

    fetcher, _ = make_fetcher(handler)
    store = MediaStore(tmp_path / "media", fetcher, edition_date="2026-12-17")

    article = Article(
        source_id=1,
        url="https://example.in/story",
        canonical_url="https://example.in/story",
        title="A story",
        image_url="https://cdn.example.in/lead.jpg",
        body_html='<p>text</p><img src="https://cdn.example.in/tracking.gif"><img src="https://cdn.example.in/chart.png">',
        edition_date=dt.date(2026, 12, 17),
    )

    records = await store.capture_article(article, caption="A caption", credit="PTI")

    stored = [r for r in records if r.status == "stored"]
    assert stored, records
    lead = [r for r in stored if "lead" in r.orig_url][0]
    assert lead.width == 1200 and lead.height == 800
    assert lead.credit == "PTI" and lead.caption == "A caption"
    assert lead.local_path and (tmp_path / lead.local_path).exists()
    # The tracking pixel is skipped, and the inline chart is kept.
    assert any(r.status == "skipped" for r in records)
    assert any(r.is_chart for r in stored)
    # body_html now points at the local copy
    assert "/media/" in article.body_html
    assert "cdn.example.in/lead.jpg" not in article.body_html


@pytest.mark.asyncio
async def test_tracking_beacons_are_never_requested(tmp_path):
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, content=_png(900, 600), headers={"content-type": "image/png"})

    fetcher, _ = make_fetcher(handler)
    store = MediaStore(tmp_path / "media", fetcher)
    asset = await store.store("https://sb.scorecardresearch.com/p?c1=2&c2=11398210")

    assert asset.status == "skipped"
    assert requested == [], "a tracker must not be fetched at all"


@pytest.mark.asyncio
async def test_relative_and_protocol_relative_srcs_are_resolved(tmp_path):
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if str(request.url).endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, content=_png(900, 600), headers={"content-type": "image/png"})

    fetcher, _ = make_fetcher(handler)
    store = MediaStore(tmp_path / "media", fetcher)
    article = Article(
        source_id=1,
        url="https://www.thehindu.com/news/national/odisha/story.ece",
        canonical_url="https://www.thehindu.com/news/national/odisha/story.ece",
        title="t",
        body_html='<img src="/themes/a.jpg"><img src="//cdn.example.in/b.jpg">',
    )
    records = await store.capture_article(article)

    urls = [r.orig_url for r in records]
    assert "https://www.thehindu.com/themes/a.jpg" in urls
    assert "https://cdn.example.in/b.jpg" in urls
    assert all(r.status == "stored" for r in records), records


@pytest.mark.asyncio
async def test_placement_gate_needs_size_credit_and_sane_ratio(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, content=_png(1200, 800), headers={"content-type": "image/png"})

    fetcher, _ = make_fetcher(handler)
    store = MediaStore(tmp_path / "media", fetcher)
    asset = await store.store("https://cdn.example.in/lead.jpg")
    media = MediaStore._record(
        Article(source_id=1, url="u", canonical_url="u", title="t"), asset, None, "PTI", None, is_chart=False
    )

    assert MediaStore.placeable(media) is True
    media.credit = None
    assert MediaStore.placeable(media) is False, "an uncredited image must not be placeable"


# ------------------------------------------------------------ edition dating


@pytest.mark.parametrize(
    "hour,expected_day",
    [(2, 17), (5, 17), (6, 18), (9, 18), (23, 18)],
)
def test_edition_date_rolls_at_6am_ist(hour, expected_day):
    moment = dt.datetime(2026, 12, 18, hour, 0, tzinfo=IST)
    assert edition_date_for(moment).day == expected_day


# --------------------------------------------------- personal-use export gate


@pytest.mark.asyncio
async def test_export_refuses_personal_only_without_the_flag(db_url):
    from paperd.ingest.pipeline import IngestPipeline

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, text="<html><body><p>Nothing here.</p></body></html>")

    fetcher, settings = make_fetcher(handler)
    source = imap_source(kind="rss", url="https://example.in/feed", rights="personal_only")
    # Seed one personal-only article directly; the adapter path is covered above.
    with session_scope(db_url) as session:
        from paperd.store.models import Source

        row = Source(key="the-ken", name="The Ken", kind="imap", rights="personal_only")
        session.add(row)
        session.flush()
        session.add(
            Article(
                source_id=row.id,
                url="https://the-ken.com/a",
                canonical_url="https://the-ken.com/a",
                title="Paid story",
                body_text="text",
                rights="personal_only",
                personal_use=True,
            )
        )

    with session_scope(db_url) as session:
        records = collect_records(session)
        assert len(records) == 1 and records[0].personal_use is True
        with pytest.raises(PersonalEditionRequired):
            assert_exportable(records, personal_edition=False)
        assert assert_exportable(records, personal_edition=True) == 1


# --------------------------------------------------------------- authority


def test_authority_accepts_both_config_shapes():
    assert _authority({"authority": 0.9}) == 0.9
    assert _authority({"weight": 1.6}) == 1.0
    assert _authority({"weight": 0.8}) == 0.5
    assert _authority({}) == 0.625
