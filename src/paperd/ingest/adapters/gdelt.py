"""GDELT 2.0 DOC API adapter.

GDELT is the breadth layer: it indexes tens of thousands of outlets worldwide
and answers "everything published about X in the last N hours", with a tone
score. What it does **not** give you is the article body - only url, title,
domain, language and a timestamp - so items arrive with ``body_status``
``feed`` and no text, and the pipeline fetches the page when
``options.fetch_body`` is true.

Endpoint (DOC 2.0 artlist):
    https://api.gdeltproject.org/api/v2/doc/doc
      ?query=odisha%20sourcenlang:english&mode=artlist&format=json
      &maxrecords=250&timespan=24h&sort=hybridrel
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.contracts import RawItem, SourceSpec
from paperd.ingest.fetch import Fetcher
from paperd.settings import settings

DATE_FORMAT = "%Y%m%dT%H%M%SZ"


def build_query_url(source: SourceSpec, base_url: str | None = None) -> str:
    from urllib.parse import quote_plus

    base = (base_url or settings.gdelt_base_url).rstrip("/")
    options = source.options or {}
    query = str(options.get("query") or source.name)
    mode = str(options.get("mode", "artlist"))
    fmt = str(options.get("format", "json"))
    max_records = int(options.get("maxrecords", 100))
    timespan = str(options.get("timespan", "24h"))
    sort = str(options.get("sort", "hybridrel"))

    parts = [
        f"query={quote_plus(query)}",
        f"mode={mode}",
        f"format={fmt}",
        f"maxrecords={max_records}",
        f"timespan={timespan}",
        f"sort={sort}",
    ]
    if options.get("sourcecountry"):
        parts.append(f"sourcecountry={options['sourcecountry']}")
    return f"{base}?{'&'.join(parts)}"


def parse_gdelt(payload: str, source: SourceSpec) -> list[RawItem]:
    """Parse a DOC 2.0 JSON body. GDELT returns plain text when it has no rows."""
    try:
        data: dict[str, Any] = json.loads(payload)
    except json.JSONDecodeError:
        return []

    items: list[RawItem] = []
    for row in data.get("articles") or []:
        url = str(row.get("url") or "").strip()
        title = str(row.get("title") or "").strip()
        if not url or not title:
            continue
        published: dt.datetime | None = None
        raw_date = str(row.get("seendate") or "")
        if raw_date:
            try:
                published = dt.datetime.strptime(raw_date, DATE_FORMAT).replace(tzinfo=dt.timezone.utc)
            except ValueError:
                published = None
        items.append(
            RawItem(
                source_key=source.key,
                url=url,
                title=title,
                summary=None,
                published_at=published,
                image_url=str(row.get("socialimage") or "") or None,
                language=str(row.get("language") or source.language)[:16],
                publisher=str(row.get("domain") or "") or None,
                url_status="direct",
                extra={
                    "aggregator": "gdelt",
                    "domain": row.get("domain"),
                    "sourcecountry": row.get("sourcecountry"),
                    "tone": row.get("tone"),
                },
            )
        )
    return items


class GdeltAdapter(Adapter):
    kind = "gdelt"
    can_carry_body = False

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
        url = build_query_url(source)
        response = await fetcher.get(url, check_robots=False)
        items = parse_gdelt(response.text, source)
        items = [i for i in items if self._after_since(i.published_at, since)]
        if limit:
            items = items[:limit]
        return AdapterResult(
            items=items,
            http_status=response.status,
            notes=[f"{source.key}: gdelt returned {len(items)} rows"],
        )
