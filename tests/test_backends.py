"""The HTML backend contract: bs4 and selectolax must behave identically.

Two parsers are only worth having if they are interchangeable. These tests run
the same fixtures through both and require the same cleaned text, the same
metadata and the same boilerplate removal - so switching `THENEWS_HTML_BACKEND`
cannot silently change what the paper prints.
"""

from __future__ import annotations

import feedparser
import pytest

from paperd.normalize import htmldom
from paperd.normalize.extract import (
    extract_from_feed_html,
    extract_from_page,
    extract_metadata,
    plain_text,
)
from paperd.normalize.htmldom import Bs4Document, available_backends, parse_html, resolve_backend

BACKENDS = available_backends()
HAS_SELECTOLAX = "selectolax" in BACKENDS
needs_selectolax = pytest.mark.skipif(not HAS_SELECTOLAX, reason="selectolax not installed")


def test_bs4_is_always_available():
    assert "bs4" in BACKENDS
    assert parse_html("<p>x</p>").backend == "bs4"


@needs_selectolax
def test_selectolax_backend_is_registered():
    assert parse_html("<p>x</p>", backend="selectolax").backend == "selectolax"


@pytest.mark.parametrize("backend", BACKENDS)
def test_page_text_is_identical_across_backends(backend, read_fixture):
    """The column text must not depend on which parser ran."""
    html = read_fixture("article.html")
    reference = extract_from_page(html, backend="bs4")
    result = extract_from_page(html, backend=backend)

    assert result.text == reference.text
    assert result.word_count == reference.word_count
    assert result.method == reference.method


@pytest.mark.parametrize("backend", BACKENDS)
def test_feed_body_is_identical_across_backends(backend, read_fixture):
    feed = feedparser.parse(read_fixture("substack.xml"))
    fragment = feed.entries[0]["content"][0]["value"]
    reference = extract_from_feed_html(fragment, backend="bs4")
    result = extract_from_feed_html(fragment, backend=backend)

    assert result.text == reference.text
    assert result.boilerplate_removed == reference.boilerplate_removed
    # The cleaning rules still fire on this backend.
    assert "Subscribe now" not in result.text
    assert "deputy director of the Takshashila" not in result.text


@pytest.mark.parametrize("backend", BACKENDS)
def test_metadata_is_identical_across_backends(backend, read_fixture):
    html = read_fixture("article.html")
    reference = extract_metadata(html, backend="bs4")
    assert extract_metadata(html, backend=backend) == reference
    assert reference["author"] == "Satyasundar Barik"


@pytest.mark.parametrize("backend", BACKENDS)
def test_plain_text_is_identical_across_backends(backend):
    fragment = "<p>Hello <b>there</b>, &amp; welcome.</p><script>bad()</script>"
    reference = plain_text(fragment, backend="bs4")
    assert plain_text(fragment, backend=backend) == reference
    assert "bad()" not in reference
    assert reference == "Hello there, & welcome."  # no space before the comma


@needs_selectolax
def test_furniture_removal_matches_across_backends(read_fixture):
    """Same DOM cleaning decisions, whichever tree walker runs them."""
    html = read_fixture("article.html")
    bs4_text = parse_html(html, backend="bs4")
    lexbor_text = parse_html(html, backend="selectolax")
    for doc in (bs4_text, lexbor_text):
        doc.remove(("nav", "footer", "script", "style", "[class*='author-bio']", "[class*='related']"))
    assert bs4_text.text() == lexbor_text.text()


def test_missing_selectolax_falls_back_to_bs4(monkeypatch, caplog):
    """A wheel installed without the speed extra must still run."""
    monkeypatch.setattr(htmldom, "SELECTOLAX_AVAILABLE", False)
    monkeypatch.setattr(htmldom, "BACKENDS", {"bs4": Bs4Document})

    assert resolve_backend("selectolax") == "bs4"
    assert parse_html("<p>x</p>", backend="selectolax").backend == "bs4"
    assert any("not installed" in record.getMessage() for record in caplog.records)


def test_auto_prefers_selectolax_when_present():
    expected = "selectolax" if HAS_SELECTOLAX else "bs4"
    assert resolve_backend("auto") == expected


def test_unknown_backend_warns_and_uses_bs4(caplog):
    assert resolve_backend("html5lib") == "bs4"
    assert parse_html("<p>x</p>", backend="nonsense").backend == "bs4"
    assert any("unknown HTML backend" in record.getMessage() for record in caplog.records)


def test_env_setting_selects_the_backend(monkeypatch):
    from paperd.settings import Settings

    assert Settings().html_backend in {"bs4", "selectolax", "auto"}
    monkeypatch.setenv("PAPERD_HTML_BACKEND", "selectolax")
    assert Settings().html_backend == "selectolax"
