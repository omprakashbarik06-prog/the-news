"""Adapter contract.

An adapter's only job is *discovery*: turn one configured source into
``RawItem`` objects plus the HTTP validators needed for the next run. It never
touches the database, never extracts bodies and never decides sections - the
pipeline does that, so every source gets identical treatment.
"""

from __future__ import annotations

import abc
import datetime as dt
from dataclasses import dataclass, field

from paperd.contracts import RawItem, SourceSpec
from paperd.ingest.fetch import Fetcher


@dataclass(slots=True)
class AdapterResult:
    items: list[RawItem] = field(default_factory=list)
    http_status: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    notes: list[str] = field(default_factory=list)


class Adapter(abc.ABC):
    """Base class for every source kind."""

    kind: str = "base"
    #: whether the adapter can carry a full body inside the feed
    can_carry_body: bool = False

    @abc.abstractmethod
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
        """Return the items this source currently offers."""

    # -- helpers shared by subclasses -------------------------------------

    @staticmethod
    def _after_since(published: dt.datetime | None, since: dt.datetime | None) -> bool:
        """True when the item is new enough to keep (items with no date are kept)."""
        if since is None or published is None:
            return True
        if published.tzinfo is None:
            published = published.replace(tzinfo=dt.timezone.utc)
        return published >= since
