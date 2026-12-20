"""robots.txt - fetched once per domain per day, cached, obeyed.

This is a guardrail, not a courtesy. A ``Disallow`` is a hard skip: the URL is
never requested, and the article is recorded with ``drop_reason="robots"`` so the
gap is visible rather than mysterious. A ``Crawl-delay`` becomes the minimum
spacing for that host, which is the one thing that overrides "no pacing".

The robots.txt file itself is fetched through the same polite client but with
the check disabled, or every fetch would recurse into itself.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from paperd.store.cache import JsonCache

log = logging.getLogger(__name__)

TTL = dt.timedelta(hours=24)

#: The longest Crawl-delay we will honour. A publisher is entitled to ask for any
#: spacing it likes, and some ask for an hour or a day - but a run that sleeps for one
#: host's hour never finishes, and the 06:00 paper is the whole point. Above this, the
#: host is skipped for the run and named in the log, which is both politer and more
#: honest than pretending to respect it by sleeping through the morning.
MAX_CRAWL_DELAY = 60.0
EMPTY_ROBOTS = "User-agent: *\nAllow: /\n"


class RobotsCache:
    """Per-domain robots.txt decisions, cached on disk for a day."""

    def __init__(self, cache_dir: str | Path, user_agent: str) -> None:
        self.user_agent = user_agent
        self._cache = JsonCache(Path(cache_dir) / "robots.json", max_entries=5000)
        self._parsers: dict[str, RobotFileParser] = {}

    async def allow(self, fetcher, url: str) -> tuple[bool, float | None]:
        """Return ``(allowed, crawl_delay)`` for ``url``."""
        host = urlsplit(url).netloc.lower()
        if not host:
            return True, None
        parser = await self._parser(fetcher, host)
        if parser is None:
            return True, None
        allowed = parser.can_fetch(self.user_agent, url)
        delay = parser.crawl_delay(self.user_agent)
        if not allowed:
            log.info("robots.txt disallows %s", url)
        if delay and float(delay) > MAX_CRAWL_DELAY:
            # measured on a real run: one host's Crawl-delay stalled the whole ingest
            # for 59 minutes, between 13:22 and 14:21 in the log, with nothing written
            # in between. The pipeline looked hung and was not.
            log.info(
                "robots.txt asks for %.0fs between requests to %s - over the %.0fs "
                "limit, so this host is skipped for this run", float(delay), host,
                MAX_CRAWL_DELAY)
            return False, None
        return allowed, float(delay) if delay else None

    async def _parser(self, fetcher, host: str) -> RobotFileParser | None:
        if host in self._parsers:
            return self._parsers[host]

        entry = self._cache.get(host) or {}
        fetched_at = entry.get("fetched_at")
        stale = True
        if fetched_at:
            try:
                age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(fetched_at)
                stale = age > TTL
            except ValueError:
                stale = True

        if stale:
            text = EMPTY_ROBOTS
            status = 200
            try:
                response = await fetcher.get(
                    f"https://{host}/robots.txt", check_robots=False, max_bytes=512_000
                )
                text = response.text or EMPTY_ROBOTS
                status = response.status
            except Exception as exc:  # noqa: BLE001 - a missing robots.txt means "allowed"
                log.debug("robots.txt unavailable for %s: %s", host, exc)
                text, status = EMPTY_ROBOTS, 0
            entry = {
                "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "status": status,
                "text": text[:200_000],
            }
            self._cache.put(host, entry)
            self._cache.flush()

        parser = RobotFileParser()
        parser.parse((entry.get("text") or EMPTY_ROBOTS).splitlines())
        self._parsers[host] = parser
        return parser

    def flush(self) -> None:
        self._cache.flush()
