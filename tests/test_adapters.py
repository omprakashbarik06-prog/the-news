"""Adapters: parsing recorded fixtures, no network."""

from __future__ import annotations

import datetime as dt

from paperd.ingest.adapters.bing import parse_bing, unwrap_bing_url
from paperd.ingest.adapters.gdelt import build_query_url, parse_gdelt
from paperd.ingest.adapters.google_news import (
    _clean_google_summary,
    build_feed_url,
    parse_google_news,
)
from paperd.ingest.adapters.opml import parse_opml
from paperd.ingest.adapters.rss import parse_feed
from paperd.contracts import SourceSpec


def _rss_source(**kwargs) -> SourceSpec:
    base = dict(key="hindu-test", name="The Hindu", kind="rss", section="odisha", publisher="The Hindu")
    base.update(kwargs)
    return SourceSpec(**base)


def test_rss_parses_hindu_fixture(read_fixture):
    items = parse_feed(read_fixture("hindu.rss.xml"), _rss_source())
    assert len(items) == 2
    first = items[0]
    assert first.title
    assert first.url.startswith("https://www.thehindu.com/")
    assert first.published_at is not None and first.published_at.tzinfo is not None
    assert first.image_url is not None
    assert first.publisher == "The Hindu"
    assert first.source_key == "hindu-test"


def test_rss_parses_toi_fixture(read_fixture):
    items = parse_feed(read_fixture("toi.rss.xml"), _rss_source(key="toi", name="TOI"))
    assert items
    assert items[0].author  # TOI ships an author element
    assert items[0].summary


def test_rss_skips_entries_without_link_or_title():
    xml = """<rss version="2.0"><channel><title>t</title>
      <item><title>No link here</title></item>
      <item><link>https://example.in/a</link><title>A story</title></item>
    </channel></rss>"""
    items = parse_feed(xml, _rss_source())
    assert len(items) == 1
    assert items[0].url == "https://example.in/a"


def test_google_news_parses_and_keeps_google_url(read_fixture):
    source = SourceSpec(key="gnews", name="Google News", kind="google_news", section="national")
    items = parse_google_news(read_fixture("google_news.rss.xml"), source)
    assert len(items) == 2
    for item in items:
        assert item.summary is None  # cluster text is not a dek
        assert item.url.startswith("https://news.google.com/")
        assert item.url_status == "unresolved"
        assert item.publisher  # publisher name from <source>
        assert " - " not in item.title[-40:] or item.publisher not in item.title


def test_google_news_summary_cluster_is_dropped():
    cluster = (
        "Indian Billionaire Mukesh Ambani's Reliance, Partners To Develop Oilfield Venezuela "
        "Forbes Reliance ONGC Videsh and Repsol plan 30-fold increase Telegraph India "
        "See more headlines and perspectives on Google News"
    )
    assert _clean_google_summary(cluster) is None
    assert _clean_google_summary("A single clean sentence about the story.") == (
        "A single clean sentence about the story."
    )


def test_google_news_feed_url_builders():
    url = build_feed_url(query="Odisha government")
    assert url.startswith("https://news.google.com/rss/search?q=Odisha+government")
    assert "ceid=IN:en" in url
    assert build_feed_url(topic="business").endswith("BUSINESS?hl=en-IN&gl=IN&ceid=IN:en")


def test_bing_unwraps_apiclick_wrapper(read_fixture):
    items = parse_bing(read_fixture("bing.rss.xml"), _rss_source(key="bing", kind="bing"))
    assert items
    for item in items:
        assert "bing.com" not in item.url
        assert item.url.startswith("http")
        assert item.url_status == "resolved"


def test_bing_unwrap_passthrough():
    assert unwrap_bing_url("https://example.in/story") == "https://example.in/story"
    wrapped = (
        "https://www.bing.com/news/apiclick.aspx?ref=FexRss&aid=&tid=abc"
        "&url=https%3a%2f%2fexample.in%2fstory&c=1"
    )
    assert unwrap_bing_url(wrapped) == "https://example.in/story"


def test_gdelt_parse(read_fixture):
    source = SourceSpec(
        key="gdelt-odisha", name="GDELT", kind="gdelt", section="odisha",
        options={"query": "odisha sourcelang:english"},
    )
    items = parse_gdelt(read_fixture("gdelt.json"), source)
    assert len(items) == 2
    assert items[0].published_at == dt.datetime(2026, 12, 18, 4, 15, tzinfo=dt.timezone.utc)
    assert items[0].publisher == "example-news.in"
    assert items[0].extra["aggregator"] == "gdelt"


def test_gdelt_handles_plain_text_error_body():
    source = SourceSpec(key="g", name="GDELT", kind="gdelt", options={"query": "x"})
    assert parse_gdelt("Your query was too short", source) == []


def test_gdelt_query_url_contains_options():
    source = SourceSpec(
        key="g", name="GDELT", kind="gdelt",
        options={"query": "odisha", "maxrecords": 25, "timespan": "6h", "sourcecountry": "IN"},
    )
    url = build_query_url(source)
    assert "mode=artlist" in url and "maxrecords=25" in url and "timespan=6h" in url
    assert "sourcecountry=IN" in url


def test_opml_import_dedupes_keys(read_fixture, tmp_path):
    path = tmp_path / "feeds.opml"
    path.write_text(read_fixture("feeds.opml"), encoding="utf-8")
    specs = parse_opml(path, aggregator="feedly")
    assert len(specs) == 4
    assert len({s.key for s in specs}) == 4
    assert specs[0].url == "https://scroll.in/feed"
    assert specs[0].options["aggregator"] == "feedly"
    assert any(s.key.startswith("the-wire") for s in specs)


def test_gdelt_article_list_feed_parses_without_deks():
    """GDELT's GAL feed carries a title, a link and a date - no description.

    It is added for breadth (outlets we have not configured), so the parser must
    accept items with no summary and leave the body to be fetched from the
    publisher rather than inventing one.
    """
    from pathlib import Path

    xml = (Path(__file__).parent / "fixtures" / "gdelt_gal.rss.xml").read_text()
    source = _rss_source(
        key="gdelt-article-list", name="GDELT - Global Article List",
        url="https://data.gdeltproject.org/gdeltv3/gal/feed.rss",
        publisher="GDELT", section="world", weight=0.6,
        rights="excerpt", lane="aggregator",
    )
    items = parse_feed(xml, source, limit=60)

    assert len(items) == 3
    assert items[0].title.startswith("UK seeks Trump backing")
    assert items[0].url.startswith("https://www.theguardian.com/world/")
    assert not items[0].summary, "GAL has no dek; the body comes from the publisher"
    assert items[0].published_at is not None
