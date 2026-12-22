"""Typed contracts that cross stage boundaries.

Stage 1 (ingest) produces ``RawItem`` from adapters and stores normalised
``Article`` rows. Stage 2 (editorial) reads rows via ``paperd.export`` and
must not need to know which adapter produced them - hence the flat shape here.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Literal

SourceKind = Literal["rss", "google_news", "gdelt", "substack", "opml", "bing"]


@dataclass(slots=True)
class SourceSpec:
    """A source as declared in config/sources.yaml (or created by `opml import`)."""

    key: str
    name: str
    kind: SourceKind
    url: str | None = None
    publisher: str | None = None
    section: str | None = None
    language: str = "en"
    enabled: bool = True
    weight: float = 1.0
    preserve_body: bool = False
    #: full_text | excerpt | headline_link | personal_only - what we may do with
    #: this source's text. Recorded on every article and enforced at render.
    rights: str = "excerpt"
    #: verbatim_newsletter (Lane A) | aggregator (Lane B)
    lane: str = "aggregator"
    #: parked by the operator: no feed URL yet, deliberately not counted as a gap
    deferred: bool = False
    #: 0..1 editorial authority (the A term of the score); derived from weight
    authority: float = 0.75
    notes: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RawItem:
    """One story as the adapter found it, before fetching/extraction/dedupe."""

    source_key: str
    url: str
    title: str
    guid: str | None = None
    summary: str | None = None
    content_html: str | None = None
    author: str | None = None
    published_at: dt.datetime | None = None
    image_url: str | None = None
    language: str = "en"
    publisher: str | None = None
    url_status: str = "direct"  # direct | resolved | unresolved
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractedBody:
    """Result of turning an article page (or a full-text feed entry) into column text."""

    text: str
    word_count: int = 0
    char_count: int = 0
    image_url: str | None = None
    image_width: int | None = None
    image_height: int | None = None
    image_credit: str | None = None
    image_caption: str | None = None
    author: str | None = None
    published_at: dt.datetime | None = None
    title: str | None = None
    boilerplate_removed: int = 0
    method: str = "heuristic"


@dataclass(slots=True)
class SourceResult:
    """Per-source outcome of one ingest run."""

    source_key: str
    status: str = "ok"  # ok | not_modified | failed
    http_status: int | None = None
    items_seen: int = 0
    articles_new: int = 0
    duplicates: int = 0
    bodies_fetched: int = 0
    errors: list[str] = field(default_factory=list)
    duration_ms: int = 0


@dataclass(slots=True)
class RunReport:
    """Outcome of one ingest run, persisted to ``ingest_runs``."""

    run_id: int | None = None
    started_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc))
    finished_at: dt.datetime | None = None
    status: str = "running"
    sources_total: int = 0
    sources_failed: int = 0
    items_seen: int = 0
    articles_new: int = 0
    duplicates_skipped: int = 0
    bodies_fetched: int = 0
    #: URLs robots.txt told us to leave alone. The counter existed on the fetcher and
    #: nothing ever read it, so a run could quietly lose pictures - or a whole source -
    #: and the only way to find out was to grep the log by hand.
    blocked_by_robots: int = 0
    #: sources the wall-clock budget stopped before they were reached. Not failures -
    #: a run that is killed mid-fetch loses the whole edition; one that stops early
    #: loses the feeds it had not reached and still prints.
    sources_skipped: int = 0
    #: URLs refused by the host blocklist. Not a failure - an editorial decision not to
    #: ask that publisher for anything, applied before a single byte is sent.
    blocked_by_policy: int = 0
    per_source: list[SourceResult] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"sources={self.sources_total} failed={self.sources_failed} "
            f"seen={self.items_seen} new={self.articles_new} "
            f"dups={self.duplicates_skipped} bodies={self.bodies_fetched}"
            + (f" robots-blocked={self.blocked_by_robots}"
               if self.blocked_by_robots else "")
            + (f" budget-skipped={self.sources_skipped}"
               if self.sources_skipped else "")
            + (f" blocked-hosts={self.blocked_by_policy}"
               if self.blocked_by_policy else "")
        )
