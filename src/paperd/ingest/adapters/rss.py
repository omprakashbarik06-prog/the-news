"""RSS 2.0 / Atom / RDF adapter - the workhorse.

One parser serves The Hindu, TOI, Indian Express, NDTV, newsletters and every
feed that arrives through an OPML export from Feedly/Inoreader, because
feedparser normalises the dialects. ``parse_feed`` is deliberately synchronous
and transport-free so it can be tested against recorded fixtures.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from typing import Any

import feedparser

from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.contracts import RawItem, SourceSpec
from paperd.normalize.extract import parse_datetime, plain_text
from paperd.ingest.fetch import Fetcher

IMAGE_KEYS = ("media_content", "media_thumbnail", "links", "enclosures")


def _first_image(entry: Any) -> str | None:
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key) or []:
            url = media.get("url")
            if url:
                return str(url)
    for enclosure in entry.get("enclosures") or []:
        if str(enclosure.get("type", "")).startswith("image/") and enclosure.get("href"):
            return str(enclosure["href"])
    for link in entry.get("links") or []:
        if str(link.get("rel", "")) == "enclosure" and str(link.get("type", "")).startswith("image/"):
            return str(link.get("href"))
    # Last resort: first <img> in the summary/content HTML.
    html_blob = ""
    if entry.get("content"):
        html_blob = str(entry["content"][0].get("value", ""))
    html_blob = html_blob or str(entry.get("summary", ""))
    match = re.search(r'<img[^>]+src="([^"]+)"', html_blob, re.IGNORECASE)
    return match.group(1) if match else None


def _entry_datetime(entry: Any) -> dt.datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(key)
        if parsed:
            return dt.datetime.fromtimestamp(calendar.timegm(parsed), tz=dt.timezone.utc)
    for key in ("published", "updated", "created", "dc_date"):
        value = entry.get(key)
        if value:
            parsed_dt = parse_datetime(str(value))
            if parsed_dt:
                return parsed_dt
    return None


def _entry_body(entry: Any) -> str | None:
    content = entry.get("content")
    if content:
        best = max(content, key=lambda c: len(str(c.get("value", ""))))
        value = str(best.get("value", ""))
        if value.strip():
            return value
    summary = entry.get("summary")
    return str(summary) if summary and str(summary).strip() else None


def _entry_author(entry: Any) -> str | None:
    author = entry.get("author") or entry.get("dc_creator")
    if not author:
        detail = entry.get("authors") or []
        if detail and isinstance(detail, list) and detail[0].get("name"):
            author = detail[0]["name"]
    if not author:
        return None
    text = plain_text(str(author))
    text = re.sub(r"^(by|written by)\s+", "", text, flags=re.IGNORECASE)
    return text[:300] or None


def parse_feed(text: str, source: SourceSpec, *, limit: int | None = None) -> list[RawItem]:
    """Parse feed text into RawItems. No network, no DB - pure function."""
    parsed = feedparser.parse(text)
    items: list[RawItem] = []
    for entry in parsed.entries[: limit or None]:
        link = str(entry.get("link") or entry.get("id") or "").strip()
        title = plain_text(str(entry.get("title", "")))
        if not link or not title:
            continue

        tags = [str(t.get("term", "")).strip() for t in entry.get("tags") or [] if t.get("term")]
        items.append(
            RawItem(
                source_key=source.key,
                url=link,
                title=title,
                guid=str(entry.get("id") or entry.get("guid") or "") or None,
                summary=plain_text(str(entry.get("summary", "")))[:2000] or None,
                content_html=_entry_body(entry),
                author=_entry_author(entry),
                published_at=_entry_datetime(entry),
                image_url=_first_image(entry),
                language=source.language,
                publisher=source.publisher or source.name,
                extra={"tags": tags[:12], "feed_title": str(parsed.feed.get("title", ""))[:200]},
            )
        )
    return items


class RssAdapter(Adapter):
    kind = "rss"
    can_carry_body = True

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
            # a published feed is a syndication endpoint, not a crawled page
            check_robots=not fetcher.settings.robots_exempt_feeds,
        )
        if response.not_modified:
            return AdapterResult(http_status=304, not_modified=True, etag=etag, last_modified=last_modified)

        items = parse_feed(response.text, source, limit=None)
        items = [i for i in items if self._after_since(i.published_at, since)]
        if limit:
            items = items[:limit]
        return AdapterResult(
            items=items,
            http_status=response.status,
            etag=response.etag,
            last_modified=response.last_modified,
        )
