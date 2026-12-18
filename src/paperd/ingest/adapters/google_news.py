"""Google News RSS adapter, including real-URL resolution.

Google News gives you an opaque ``news.google.com/rss/articles/CBMi...`` link,
not the publisher URL. Two consequences for a newspaper pipeline: the column
would print Google's URL, and dedupe would miss the same story arriving from
The Hindu's own feed.

Resolution is done the way the web client does it: read the article page for
``data-n-a-sg`` / ``data-n-a-ts``, then POST the ``Fbv4je`` RPC to
``/_/DotsSplashUi/data/batchexecute`` and read the publisher URL out of the
response. Every step is best-effort - an unresolved item is stored with
``url_status="unresolved"`` and its publisher name, never dropped.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

import feedparser

from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.store.cache import JsonCache
from paperd.contracts import RawItem, SourceSpec
from paperd.normalize.extract import parse_datetime, plain_text
from paperd.ingest.fetch import Fetcher, FetchError
from paperd.settings import settings

BATCH_URL = "/_/DotsSplashUi/data/batchexecute"
ARTICLE_RE = re.compile(r"/articles/([^?]+)")
URL_IN_RESPONSE = re.compile(r'https?://(?!news\.google)[^\\"]{10,300}')


def build_feed_url(
    *,
    query: str | None = None,
    topic: str | None = None,
    locale: dict[str, str] | None = None,
    base_url: str | None = None,
) -> str:
    """Compose a Google News RSS URL for a topic feed or a free-text query."""
    base = (base_url or settings.google_news_base_url).rstrip("/")
    loc = locale or {"hl": "en-IN", "gl": "IN", "ceid": "IN:en"}
    qs = "&".join(f"{k}={v}" for k, v in loc.items())
    if query:
        from urllib.parse import quote_plus

        return f"{base}/rss/search?q={quote_plus(query)}&{qs}"
    if topic:
        return f"{base}/rss/headlines/section/topic/{topic.upper()}?{qs}"
    return f"{base}/rss?{qs}"


def _strip_publisher_suffix(title: str, publisher: str | None) -> str:
    if not publisher:
        return title
    for sep in (" - ", " | ", " — "):
        suffix = f"{sep}{publisher}"
        if title.endswith(suffix):
            return title[: -len(suffix)].strip()
    return title


GOOGLE_TAIL = re.compile(r"see\s+more\s+headlines.*$", re.IGNORECASE | re.DOTALL)


def _clean_google_summary(raw: str) -> str | None:
    """Google News descriptions are a cluster of related headlines, not a dek.

    Keeping them would put six rival headlines into one newspaper column, so
    anything that looks like a cluster is dropped rather than cleaned.
    """
    text = GOOGLE_TAIL.sub("", plain_text(raw)).strip(" |\u2013-\u00b7")
    if not text or len(text) > 140 or " | " in text:
        return None
    return text


def parse_google_news(text: str, source: SourceSpec, *, limit: int | None = None) -> list[RawItem]:
    parsed = feedparser.parse(text)
    items: list[RawItem] = []
    for entry in parsed.entries[: limit or None]:
        link = str(entry.get("link") or "").strip()
        publisher = str((entry.get("source") or {}).get("title") or "").strip() or None
        title = plain_text(str(entry.get("title", "")))
        title = _strip_publisher_suffix(title, publisher)
        if not link or not title:
            continue
        items.append(
            RawItem(
                source_key=source.key,
                url=link,
                title=title,
                guid=str(entry.get("id") or "") or None,
                # Google's description is a cluster of rival headlines, not a
                # dek: dropped by default, kept only if the source asks for it.
                summary=(
                    _clean_google_summary(str(entry.get("summary", "")))
                    if source.options.get("keep_summary")
                    else None
                ),
                published_at=parse_datetime(str(entry.get("published", ""))) or None,
                language=source.language,
                publisher=publisher or "Google News",
                url_status="unresolved",
                extra={
                    "aggregator": "google_news",
                    "publisher_home": (entry.get("source") or {}).get("href"),
                },
            )
        )
    return items


async def resolve_google_news_url(url: str, fetcher: Fetcher) -> str | None:
    """Return the publisher URL behind a Google News link, or None."""
    match = ARTICLE_RE.search(url)
    if not match:
        return None
    article_id = match.group(1)
    host = settings.google_news_base_url.rstrip("/")

    try:
        page = await fetcher.get(
            f"{host}/rss/articles/{article_id}",
            check_robots=not fetcher.settings.robots_exempt_feeds,
        )
    except FetchError:
        return None

    sig = re.search(r'data-n-a-sg="([^"]+)"', page.text)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page.text)
    if not (sig and ts):
        return None

    payload = [
        "garturlreq",
        [
            ["X", "X", ["X", "X"], None, None, 1, 1, "IN:en", None, 1, None, None, None, None, None, 0, 1],
            "X",
            "X",
            1,
            [1, 1, 1],
            1,
            1,
            None,
            0,
            0,
            None,
            0,
        ],
        article_id,
        ts.group(1),
        sig.group(1),
    ]
    body = json.dumps([[["Fbv4je", json.dumps(payload)]]])

    try:
        response = await fetcher._client.post(  # noqa: SLF001 - internal client is intentional
            f"{host}{BATCH_URL}",
            content=f"f.req={body}",
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "User-Agent": fetcher.settings.user_agent,
            },
        )
    except Exception:
        return None

    if response.status_code != 200:
        return None
    found = URL_IN_RESPONSE.search(response.text)
    return found.group(0) if found else None


def _resolution_cache() -> JsonCache:
    return JsonCache(settings.cache_dir / "google_news_urls.json")


class GoogleNewsAdapter(Adapter):
    kind = "google_news"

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
        url = source.url or build_feed_url(
            query=source.options.get("query"),
            topic=source.options.get("topic"),
            locale=source.options.get("locale"),
        )
        response = await fetcher.get(
            url,
            etag=etag,
            last_modified=last_modified,
            check_robots=not fetcher.settings.robots_exempt_feeds,
        )
        if response.not_modified:
            return AdapterResult(http_status=304, not_modified=True, etag=etag, last_modified=last_modified)

        items = parse_google_news(response.text, source)
        items = [i for i in items if self._after_since(i.published_at, since)]
        if limit:
            items = items[:limit]

        resolve_budget = int(source.options.get("resolve_urls", 0) or 0)
        notes: list[str] = []
        if resolve_budget > 0:
            cache = _resolution_cache()
            resolved = 0
            cached = 0
            for item in items:
                known = cache.get(item.url)
                if known:
                    item.extra["google_url"] = item.url
                    item.url = str(known)
                    item.url_status = "resolved"
                    cached += 1
                    continue
                if resolved >= resolve_budget:
                    continue
                publisher_url = await resolve_google_news_url(item.url, fetcher)
                resolved += 1
                if publisher_url:
                    cache.put(item.url, publisher_url)
                    item.extra["google_url"] = item.url
                    item.url = publisher_url
                    item.url_status = "resolved"
            cache.flush()
            notes.append(
                f"{source.key}: resolved {resolved} new, {cached} cached, {len(items)} items"
            )

        return AdapterResult(
            items=items,
            http_status=response.status,
            etag=response.etag,
            last_modified=response.last_modified,
            notes=notes,
        )


def _unused(*_: Any) -> None:  # pragma: no cover - keeps type checkers quiet
    return None
