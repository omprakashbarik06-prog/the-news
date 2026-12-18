"""Adapter registry: source ``kind`` -> implementation."""

from __future__ import annotations

from paperd.ingest.adapters.authed_web import AuthedWebAdapter
from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.ingest.adapters.bing import BingNewsAdapter
from paperd.ingest.adapters.gdelt import GdeltAdapter
from paperd.ingest.adapters.imap_newsletter import ImapNewsletterAdapter
from paperd.ingest.adapters.google_news import GoogleNewsAdapter
from paperd.ingest.adapters.opml import parse_opml
from paperd.ingest.adapters.rss import RssAdapter, parse_feed
from paperd.ingest.adapters.substack import SubstackAdapter

ADAPTERS: dict[str, type[Adapter]] = {
    "rss": RssAdapter,
    "substack": SubstackAdapter,
    "google_news": GoogleNewsAdapter,
    "gdelt": GdeltAdapter,
    "bing": BingNewsAdapter,
    "imap": ImapNewsletterAdapter,
    "authed_web": AuthedWebAdapter,
}


def get_adapter(kind: str) -> Adapter:
    try:
        return ADAPTERS[kind]()
    except KeyError as exc:
        raise ValueError(f"unknown source kind: {kind!r} (have: {sorted(ADAPTERS)})") from exc


__all__ = [
    "ADAPTERS",
    "Adapter",
    "AdapterResult",
    "AuthedWebAdapter",
    "BingNewsAdapter",
    "ImapNewsletterAdapter",
    "GdeltAdapter",
    "GoogleNewsAdapter",
    "RssAdapter",
    "SubstackAdapter",
    "get_adapter",
    "parse_feed",
    "parse_opml",
]
