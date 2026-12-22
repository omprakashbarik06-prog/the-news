"""Runtime settings. Everything is env-overridable, nothing is hardcoded per machine.

Every default is a ``default_factory``, not a value computed at import: a field
default would be frozen the moment this module is imported, so ``Settings()``
could never reflect a changed environment (which breaks tests and any embedder
that sets an env var before constructing its own snapshot). The module-level
``settings`` object is still a per-process snapshot - import it and pass it
around; construct a new ``Settings()`` only when you want to re-read the env.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env_str(name, "1" if default else "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable config snapshot, built from the environment on construction."""

    database_url: str = field(
        default_factory=lambda: _env_str(
            "PAPERD_DATABASE_URL",
            f"sqlite+pysqlite:///{PROJECT_ROOT / 'data' / 'paperd.db'}",
        )
    )
    config_dir: Path = field(
        default_factory=lambda: Path(_env_str("PAPERD_CONFIG_DIR", str(PROJECT_ROOT / "config")))
    )
    cache_dir: Path = field(
        default_factory=lambda: Path(_env_str("PAPERD_CACHE_DIR", str(PROJECT_ROOT / "data" / "cache")))
    )

    user_agent: str = field(
        default_factory=lambda: _env_str(
            "PAPERD_USER_AGENT",
            "TheNewsBot/0.1 (+https://github.com/omprakashbarik06-prog/the-news)",
        )
    )
    #: Used only after a publisher's firewall refuses the bot user-agent. The feed is
    #: public and robots.txt has already been checked; some WAFs simply will not serve
    #: anything that does not look like a browser. Set PAPERD_BROWSER_UA="" to disable
    #: the retry and let the source fail instead.
    browser_user_agent: str = field(
        default_factory=lambda: _env_str(
            "PAPERD_BROWSER_UA",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        )
    )
    request_timeout: float = field(default_factory=lambda: _env_float("PAPERD_REQUEST_TIMEOUT", 20.0))
    max_retries: int = field(default_factory=lambda: _env_int("PAPERD_MAX_RETRIES", 3))
    concurrency: int = field(default_factory=lambda: _env_int("PAPERD_CONCURRENCY", 12))
    # No artificial pacing by default: throughput comes from concurrency, not
    # from sleeping. Politeness is enforced instead by a per-host connection cap
    # and by robots.txt Crawl-delay, which is honoured when a site asks for one.
    # Two seconds between requests to the same host. Measured, 1,500 bodies cost
    # about four minutes at this spacing, well inside a twenty-minute run - so the
    # slower rate buys politeness at no cost to the schedule. Set 0 for a personal
    # edition run once a day; the per-host and global caps still apply.
    per_host_delay: float = field(default_factory=lambda: _env_float("PAPERD_PER_HOST_DELAY", 2.0))
    max_per_host: int = field(default_factory=lambda: _env_int("PAPERD_MAX_PER_HOST", 3))
    respect_robots: bool = field(default_factory=lambda: _env_bool("PAPERD_RESPECT_ROBOTS", True))
    # A published RSS/Atom/JSON feed is an endpoint offered for machine reading -
    # that is what it is for. A blanket "Disallow: /rss" in robots.txt is aimed at
    # search crawlers indexing the site, and news.google.com ships exactly that
    # while publishing its feeds for aggregators. So feed URLs are exempt by
    # default; ARTICLE pages are always robots-checked. Set to 0 for the strictest
    # reading of robots.txt (which drops Google News entirely).
    robots_exempt_feeds: bool = field(
        default_factory=lambda: _env_bool("PAPERD_ROBOTS_EXEMPT_FEEDS", True)
    )

    fetch_bodies: bool = field(default_factory=lambda: _env_bool("PAPERD_FETCH_BODIES", True))
    fetch_media: bool = field(default_factory=lambda: _env_bool("PAPERD_FETCH_MEDIA", True))
    body_max_bytes: int = field(default_factory=lambda: _env_int("PAPERD_BODY_MAX_BYTES", 2_000_000))
    #: Wall-clock budget for the fetch phase. A run that is about to be killed loses
    #: everything; a run that stops fetching at 150 minutes and builds the paper loses
    #: only the feeds it had not reached, and names them. 0 disables the guard.
    #:
    #: The number comes from measurement: 194 sources at a median of 2.4 seconds took
    #: 87 minutes, and the 90-minute job timeout cancelled the run at 1h30 with no
    #: edition built. The workflow timeout is now 180 minutes, and this stops fetching
    #: at 150 so the remaining stages always have room.
    ingest_budget_s: int = field(
        default_factory=lambda: _env_int("PAPERD_INGEST_BUDGET_S", 9000))
    #: Hosts never fetched, whatever surfaces them. Aggregators - Google News, GDELT,
    #: Bing - resolve to publisher URLs we never registered as sources, so removing a
    #: feed is not enough to stop one. undercurrentnews.com publishes a 60-second
    #: Crawl-delay and produced nothing in two full runs: four minutes of the morning
    #: spent waiting for a trade paper that never made the paper.
    blocked_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            h.strip().lower()
            for h in _env_str("PAPERD_BLOCKED_HOSTS",
                         "undercurrentnews.com,eyeonannapolis.net").split(",")
            if h.strip()
        )
    )
    #: How many SOURCES are ingested at once. Kept at 1: the session is a SQLAlchemy
    #: Session on SQLite and cannot serve concurrent tasks. Raise it only alongside a
    #: session-per-task change.
    source_concurrency: int = field(
        default_factory=lambda: _env_int("PAPERD_SOURCE_CONCURRENCY", 1))
    #: hard cap per article in the body pass, so one silent host cannot hold a batch
    body_timeout: float = field(default_factory=lambda: _env_float("PAPERD_BODY_TIMEOUT", 20.0))
    #: articles per batch before the pass commits its progress
    body_batch_size: int = field(default_factory=lambda: _env_int("PAPERD_BODY_BATCH", 100))

    gdelt_base_url: str = field(
        default_factory=lambda: _env_str("PAPERD_GDELT_BASE", "https://api.gdeltproject.org/api/v2/doc/doc")
    )
    google_news_base_url: str = field(
        default_factory=lambda: _env_str("PAPERD_GOOGLE_NEWS_BASE", "https://news.google.com")
    )

    # Near-duplicate threshold on 64-bit SimHash (Hamming distance).
    simhash_threshold: int = field(default_factory=lambda: _env_int("PAPERD_SIMHASH_THRESHOLD", 3))

    # Lane A: the mailbox your paid newsletters arrive in. Credentials only ever
    # come from the environment, never from a config file.
    imap_host: str = field(default_factory=lambda: _env_str("PAPERD_IMAP_HOST", ""))
    imap_port: int = field(default_factory=lambda: _env_int("PAPERD_IMAP_PORT", 993))
    imap_user: str = field(default_factory=lambda: _env_str("PAPERD_IMAP_USER", ""))
    imap_password: str = field(default_factory=lambda: _env_str("PAPERD_IMAP_PASSWORD", ""))
    imap_ssl: bool = field(default_factory=lambda: _env_bool("PAPERD_IMAP_SSL", True))

    # Personal edition: required before any `personal_only` source may be
    # exported or rendered. Off by default so a shared edition cannot leak it.
    personal_edition: bool = field(default_factory=lambda: _env_bool("PAPERD_PERSONAL_EDITION", False))

    # Media store root (downloaded images live here).
    media_dir: Path = field(
        default_factory=lambda: Path(_env_str("PAPERD_MEDIA_DIR", str(PROJECT_ROOT / "data" / "media")))
    )

    # Default rights for a source that does not declare one (see config/sources.yaml).
    default_rights: str = field(default_factory=lambda: _env_str("PAPERD_DEFAULT_RIGHTS", "excerpt"))

    # HTML parser backend for extraction: "bs4" (default, forgiving) or
    # "selectolax" (Lexbor, ~10x faster) or "auto" (selectolax when installed).
    html_backend: str = field(default_factory=lambda: _env_str("PAPERD_HTML_BACKEND", "bs4"))

    log_level: str = field(default_factory=lambda: _env_str("PAPERD_LOG_LEVEL", "INFO"))

    @property
    def sources_file(self) -> Path:
        return self.config_dir / "sources.yaml"

    @property
    def newsletters_file(self) -> Path:
        return self.config_dir / "newsletters.yaml"

    @property
    def desks_file(self) -> Path:
        return self.config_dir / "desks.yaml"

    @property
    def suppression_file(self) -> Path:
        return self.config_dir / "suppression.txt"


settings = Settings()
