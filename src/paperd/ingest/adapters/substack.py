"""Substack / newsletter adapter.

Substack feeds are RSS with the full post in ``content:encoded`` and usually no
paywall marker, so the body often arrives complete - the single best source of
"content runs intact" text for the opinion and long-read pages. Differences
from plain RSS, all handled here:

* the publisher is the publication, not the post's author (we keep both);
* ``content:encoded`` is the body, ``description`` is only the teaser;
* the feed URL may be ``<publication>.substack.com/feed`` or a custom domain
  (``theindia cable``-style newsletters often use one) - both are just URLs;
* posts are dated in the future when scheduled, so we never trust a date in
  the future: it is clamped to fetch time by the pipeline's sanity check.
"""

from __future__ import annotations

import datetime as dt

from paperd.ingest.adapters.base import AdapterResult
from paperd.ingest.adapters.rss import RssAdapter, parse_feed
from paperd.contracts import SourceSpec
from paperd.ingest.fetch import Fetcher


class SubstackAdapter(RssAdapter):
    kind = "substack"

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
        result = await super().items(
            source,
            fetcher,
            etag=etag,
            last_modified=last_modified,
            since=since,
            limit=limit,
        )
        for item in result.items:
            item.extra["newsletter"] = True
            item.extra["preserve_body"] = True
            # Newsletters self-identify in the feed title; keep it for the
            # masthead/attribution line on the opinion page.
            if not item.publisher or item.publisher == source.name:
                item.publisher = source.publisher or source.name
        return result


def substack_source(key: str, publication: str, feed_url: str, **kwargs) -> SourceSpec:
    """Convenience constructor used by config loaders and tests."""
    return SourceSpec(
        key=key,
        name=publication,
        kind="substack",
        url=feed_url,
        publisher=publication,
        preserve_body=True,
        **kwargs,
    )


__all__ = ["SubstackAdapter", "substack_source", "parse_feed"]
