"""Extraction: the part that decides whether a column looks like a newspaper."""

from __future__ import annotations

import datetime as dt

import pytest

from paperd.normalize.extract import (
    clean_paragraphs,
    extract_from_feed_html,
    extract_from_page,
    extract_metadata,
    parse_datetime,
    plain_text,
)
from paperd.normalize.htmldom import available_backends

#: Every extraction test that walks the DOM runs once per available backend.
_BACKENDS = available_backends()


@pytest.fixture(
    params=[
        pytest.param(name, marks=pytest.mark.skipif(name not in _BACKENDS, reason=f"{name} not installed"))
        for name in ("bs4", "selectolax")
    ]
)
def backend(request):
    return request.param


def test_page_extraction_drops_furniture(read_fixture, backend):
    body = extract_from_page(
        read_fixture("article.html"), "https://www.thehindu.com/x/article.ece", backend=backend
    )

    # Reporting survives.
    assert "digital land records the sole legal proof" in body.text
    assert "114 urban local bodies" in body.text
    assert body.word_count > 80

    # Furniture does not.
    for junk in (
        "About the Author",
        "two decades, focusing on mining",
        "Subscribe to our weekly Odisha newsletter",
        "Also read",
        "Read more:",
        "Advertisement",
        "Follow us on X, Facebook",
        "Copyright 2026",
        "Tags: Odisha",
    ):
        assert junk not in body.text, f"boilerplate leaked into the column: {junk!r}"


def test_page_extraction_keeps_paragraph_breaks(read_fixture, backend):
    body = extract_from_page(read_fixture("article.html"), backend=backend)
    assert "\n\n" in body.text
    assert body.text.count("\n\n") >= 2


def test_page_metadata(read_fixture, backend):
    meta = extract_metadata(read_fixture("article.html"), backend=backend)
    assert meta["author"] == "Satyasundar Barik"
    assert meta["image_url"].endswith("land-records.jpg")
    assert meta["published_at"] == dt.datetime(2026, 12, 17, 18, 40, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))


def test_feed_body_extraction_strips_promos_and_bio(read_fixture, backend):
    import feedparser

    feed = feedparser.parse(read_fixture("substack.xml"))
    html = feed.entries[0]["content"][0]["value"]
    body = extract_from_feed_html(
        html, "https://example.substack.com/p/fiscal-cost-of-freebies", backend=backend
    )

    assert "politically untouchable and fiscally invisible" in body.text
    assert "Subscribe now" not in body.text
    assert "Share this post" not in body.text
    assert "deputy director of the Takshashila" not in body.text
    assert "Follow us on X and LinkedIn" not in body.text
    assert body.method == "feed-dom"
    assert body.boilerplate_removed >= 3


def test_clean_paragraphs_typography_and_entities():
    text, removed = clean_paragraphs(
        [
            "The \u201cGovernor\u201d said it was \u201cfine\u201d \u2014 and left.",
            "&amp; the crowd &quot;cheered&quot;.",
            "",
            "About the author",
            "   ",
        ]
    )
    assert '"Governor"' in text
    assert " - and left." in text
    assert '& the crowd "cheered".' in text
    assert removed == 1


def test_clean_paragraphs_removes_short_furniture():
    text, removed = clean_paragraphs(["Real reporting here.", "ADVERTISEMENT", "Share"])
    assert text == "Real reporting here."
    assert removed == 2


def test_parse_datetime_formats():
    expected = dt.datetime(2026, 12, 17, 18, 40, tzinfo=dt.timezone.utc)
    assert parse_datetime("2026-12-17T18:40:00Z") == expected
    assert parse_datetime("Thu, 17 Dec 2026 18:40:00 GMT") == expected
    assert parse_datetime("20261217T184000Z") == dt.datetime(2026, 12, 17, 18, 40, tzinfo=dt.timezone.utc)
    assert parse_datetime("2026-12-17") == dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc)
    assert parse_datetime("") is None
    assert parse_datetime("not a date") is None


def test_plain_text_strips_tags(backend):
    assert plain_text("<p>Hello <b>there</b></p>", backend=backend) == "Hello there"


def test_empty_page_does_not_raise(backend):
    body = extract_from_page("<html><body></body></html>", backend=backend)
    assert body.text == ""
    assert body.word_count == 0


# --- extraction ladder: JSON-LD first -------------------------------------

JSONLD_PAGE = """<!DOCTYPE html><html><head><title>LD story</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@graph":[
 {"@type":"NewsArticle",
  "headline":"Odisha assembly passes land Bill",
  "articleBody":"The Odisha Assembly passed a Bill on Thursday that makes digital land records the sole proof of ownership. Officials said the rules will be notified within 90 days and that Khordha will go live first.",
  "image":{"@type":"ImageObject","url":"https://cdn.example.in/land.jpg","width":1200,"height":800,
           "creditText":"PTI","caption":"The Odisha Assembly in Bhubaneswar."}}]}
</script></head>
<body><p>Subscribe to continue</p></body></html>"""


def test_jsonld_body_beats_every_other_rung(backend):
    body = extract_from_page(JSONLD_PAGE, backend=backend)
    assert body.method == "jsonld"
    assert "digital land records the sole proof" in body.text
    assert "Subscribe to continue" not in body.text


def test_jsonld_image_metadata_is_captured(backend):
    body = extract_from_page(JSONLD_PAGE, backend=backend)
    assert body.image_url == "https://cdn.example.in/land.jpg"
    assert body.image_width == 1200 and body.image_height == 800
    assert body.image_credit == "PTI"
    assert body.image_caption == "The Odisha Assembly in Bhubaneswar."


def test_jsonld_without_a_body_is_ignored():
    html = """<html><head><script type="application/ld+json">
    {"@type":"WebSite","name":"nope"}</script></head><body><p>Short.</p></body></html>"""
    body = extract_from_page(html)
    assert body.method != "jsonld"
