"""Bing News RSS adapter.

``bing.com/news/search?q=<topic>&format=RSS`` is a legitimate, key-free
aggregator with wide Indian coverage. Its links are wrapped in
``bing.com/news/apiclick.aspx?...&url=<percent-encoded publisher url>``, so the
adapter unwraps them; that is the only difference from plain RSS. The publisher
is then taken from the unwrapped host, which is what the editorial stage needs
for attribution lines.
"""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import parse_qs, urlsplit

import feedparser

from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.contracts import RawItem, SourceSpec
from paperd.normalize.extract import parse_datetime, plain_text
from paperd.ingest.fetch import Fetcher


def unwrap_bing_url(url: str) -> str:
    """Return the publisher URL hidden inside a Bing apiclick wrapper."""
    parts = urlsplit(url)
    if "bing.com" not in parts.netloc or "apiclick" not in parts.path:
        return url
    params = parse_qs(parts.query)
    inner = params.get("url") or params.get("u")
    if inner and inner[0]:
        candidate = inner[0]
        if candidate.startswith("http"):
            return candidate
    return url


def host_of(url: str) -> str | None:
    host = urlsplit(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or None


BING_NOISE = re.compile(r"preferred\s+source\s*:?\s*[A-Za-z ]{0,20}", re.IGNORECASE)


def clean_summary(text: str) -> str | None:
    """Bing prefixes some descriptions with "Preferred Source Google Discover"."""
    cleaned = BING_NOISE.sub("", text or "").strip(" :-\u2013|\t")
    return cleaned or None


def parse_bing(text: str, source: SourceSpec, *, limit: int | None = None) -> list[RawItem]:
    parsed = feedparser.parse(text)
    items: list[RawItem] = []
    for entry in parsed.entries[: limit or None]:
        raw_link = str(entry.get("link") or "").strip()
        title = plain_text(str(entry.get("title", "")))
        if not raw_link or not title:
            continue
        link = unwrap_bing_url(raw_link)
        items.append(
            RawItem(
                source_key=source.key,
                url=link,
                title=title,
                guid=str(entry.get("id") or raw_link) or None,
                summary=clean_summary(plain_text(str(entry.get("summary", "")))[:2000]),
                published_at=parse_datetime(str(entry.get("published", ""))) or None,
                language=source.language,
                publisher=host_of(link),
                url_status="resolved" if link != raw_link else "direct",
                extra={"aggregator": "bing", "bing_url": raw_link if link != raw_link else None},
            )
        )
    return items


class BingNewsAdapter(Adapter):
    kind = "bing"

    async def items(
        self,
        source: SourceSpec,
        fetcher: Fetcher,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        since: dt.datetime | None = None,
        limit: int | None = None,
    ) -> AdapterResult:
        if not source.url:
            return AdapterResult(notes=[f"{source.key}: no url configured"])
        response = await fetcher.get(
            source.url,
            etag=etag,
            last_modified=last_modified,
            check_robots=not fetcher.settings.robots_exempt_feeds,
        )
        if response.not_modified:
            return AdapterResult(http_status=304, not_modified=True, etag=etag, last_modified=last_modified)
        items = parse_bing(response.text, source)
        items = [i for i in items if self._after_since(i.published_at, since)]
        if limit:
            items = items[:limit]
        return AdapterResult(
            items=items,
            http_status=response.status,
            etag=response.etag,
            last_modified=response.last_modified,
        )
