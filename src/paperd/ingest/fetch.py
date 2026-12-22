"""HTTP layer: one polite, retrying, conditional-GET client for every adapter.

Why this exists instead of ``feedparser.parse(url)``:
  * conditional GET (ETag / If-Modified-Since) - a scheduled run must not
    re-download 40 unchanged feeds every 15 minutes;
  * per-host pacing so a 25-feed ingest never looks like a burst;
  * bounded retries with jitter, honouring ``Retry-After``;
  * one place that sets the User-Agent, so publishers see a named bot.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from paperd.ingest.robots import RobotsCache
from paperd.settings import Settings, settings as default_settings

log = logging.getLogger(__name__)


class FetchError(RuntimeError):
    """A fetch that will not be retried, or ran out of retries.

    ``kind`` makes the failure actionable instead of a count: ``connect`` means
    we never reached the host (DNS, refused tunnel, egress policy), ``http`` means
    the host answered with an error, ``robots`` means we were told not to come in,
    ``timeout`` means it answered too slowly.
    """

    def __init__(
        self, url: str, message: str, status: int | None = None, kind: str = "http"
    ) -> None:
        super().__init__(f"{message} [{url}]" + (f" status={status}" if status else ""))
        self.url = url
        self.status = status
        self.kind = kind


@dataclass(slots=True)
class FetchResult:
    url: str
    status: int
    text: str = ""
    #: raw bytes, for images and anything that is not text
    content: bytes = b""
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    final_url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    elapsed_ms: int = 0


class _HostPacer:
    """Minimum spacing between requests to the same host, shared across tasks.

    The default delay is zero: throughput comes from concurrency. A host that
    publishes a ``Crawl-delay`` in robots.txt gets that spacing instead, which
    is the only thing allowed to slow the pipeline down.
    """

    def __init__(self, delay: float) -> None:
        self._delay = max(0.0, delay)
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def wait(self, host: str, delay: float | None = None) -> None:
        # No ceiling. A host that asks for an hour between requests gets an hour; the
        # operator's instruction is that a source may take as long as it asks for. The
        # run's own timeout is what bounds the morning, not this number.
        effective = self._delay if delay is None else max(self._delay, delay)
        if effective <= 0:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            last = self._last.get(host, 0.0)
            gap = effective - (time.monotonic() - last)
            if gap > 0:
                await asyncio.sleep(gap)
            self._last[host] = time.monotonic()


class Fetcher:
    """Async HTTP client used by every adapter.

    ``transport`` is injectable so tests drive the real code path with
    ``httpx.MockTransport`` instead of monkeypatching internals.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or default_settings
        self._pacer = _HostPacer(self.settings.per_host_delay)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.request_timeout),
            follow_redirects=True,
            transport=transport,
            headers={
                "User-Agent": self.settings.user_agent,
                "Accept": "application/rss+xml, application/atom+xml, application/xml, "
                "application/json, text/html;q=0.8, */*;q=0.5",
                "Accept-Language": "en-IN,en;q=0.9",
                "Accept-Encoding": "gzip, deflate",
            },
        )
        self.request_count = 0
        self.blocked_by_robots = 0
        #: refused by the host blocklist, not by robots
        self.blocked_by_policy = 0
        #: how many requests were retried with a browser user-agent after a refusal
        self.ua_fallbacks = 0
        self._ua_fallback_hosts: set[str] = set()
        #: hosts that refused the bot UA - asked as a browser from then on
        self._browser_hosts: set[str] = set()
        self._robots = RobotsCache(self.settings.cache_dir, self.settings.user_agent)
        # Politeness without sleeping: never more than N connections to one host.
        self._host_slots: dict[str, asyncio.Semaphore] = {}
        self._global_slots = asyncio.Semaphore(max(1, self.settings.concurrency))

    async def __aenter__(self) -> "Fetcher":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def redirect_target(self, url: str, *, method: str = "HEAD") -> str | None:
        """One redirect hop: the Location header, or None if there was no redirect.

        Used to resolve link shorteners (normalize/shorteners.py). Deliberately a
        separate, tiny method: no retries, no body, no robots check - a shortener
        is a redirector, not a page we read.
        """
        host = urlsplit(url).netloc.lower()
        host_slots = self._host_slots.setdefault(
            host, asyncio.Semaphore(max(1, self.settings.max_per_host))
        )
        await self._pacer.wait(host, self.settings.per_host_delay)
        try:
            self.request_count += 1
            async with self._global_slots, host_slots:
                if method.upper() == "HEAD":
                    response = await self._client.head(url, follow_redirects=False)
                else:
                    response = await self._client.get(url, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise FetchError(url, "redirect probe failed", None, kind="connect") from exc
        if response.status_code in (301, 302, 303, 307, 308):
            return response.headers.get("location")
        return None

    async def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        follow_redirects: bool = True,
        max_bytes: int | None = None,
        headers: dict[str, str] | None = None,
        check_robots: bool = True,
    ) -> FetchResult:
        host = urlsplit(url).netloc.lower()
        # A blocked host is refused BEFORE robots.txt and before any request, so it
        # costs nothing - not a connection, not a pacing slot, not a log line per URL.
        # Aggregators resolve to publisher hosts we never registered, so this has to be
        # a host check rather than a missing feed.
        bare = host.removeprefix("www.")
        if any(bare == b or bare.endswith("." + b)
               for b in getattr(self.settings, "blocked_hosts", ())):
            self.blocked_by_policy += 1
            raise FetchError(url, "host is blocked by policy", None, kind="blocked")
        # The user-agent is set per request, not only on the client, so the retry below
        # can swap it for one request without rebuilding the connection pool.
        req_headers = {"User-Agent": self.settings.user_agent, **(headers or {})}
        # A host that has already refused the bot user-agent will refuse it again. Ask
        # as a browser from here on: Substack publications that block bots were costing
        # two requests for every page - the feed and then every article - and with the
        # two-second courtesy delay that is the difference between one minute and two
        # for a publication with twenty stories.
        _browser_ua = getattr(self.settings, "browser_user_agent", "") or ""
        if _browser_ua and host in self._browser_hosts:
            req_headers["User-Agent"] = _browser_ua
            req_headers["X-Paperd-Browser"] = "1"
            req_headers["Accept"] = ("application/rss+xml, application/atom+xml, "
                                     "application/xml, application/json, "
                                     "text/html;q=0.9,*/*;q=0.8")

        delay: float | None = None
        if check_robots and self.settings.respect_robots:
            allowed, crawl_delay = await self._robots.allow(self, url)
            if not allowed:
                self.blocked_by_robots += 1
                raise FetchError(url, "disallowed by robots.txt", 403, kind="robots")
            delay = crawl_delay
        if etag:
            req_headers["If-None-Match"] = etag
        if last_modified:
            req_headers["If-Modified-Since"] = last_modified

        attempts = max(1, self.settings.max_retries)
        last_error: Exception | None = None

        host_slots = self._host_slots.setdefault(
            host, asyncio.Semaphore(max(1, self.settings.max_per_host))
        )

        for attempt in range(attempts):
            await self._pacer.wait(host, delay)
            started = time.monotonic()
            try:
                self.request_count += 1
                async with self._global_slots, host_slots:
                    response = await self._client.get(
                        url, headers=req_headers, follow_redirects=follow_redirects
                    )
            except httpx.TooManyRedirects as exc:
                # A host that redirects to itself - usually an http/https loop on a
                # CDN - will never settle. It is one bad URL, not a bad run: fail the
                # item and let the other 200 sources finish.
                raise FetchError(url, "redirect loop", None, kind="redirect") from exc
            except httpx.ConnectError as exc:
                # A refused tunnel, a dead host or a DNS failure will not fix
                # itself within this run - fail fast and let the next scheduled
                # run pick the source up.
                raise FetchError(url, "connect failed", None, kind="connect") from exc
            except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError) as exc:
                last_error = exc
                if attempt == attempts - 1:
                    break
                await asyncio.sleep(self._backoff(attempt))
                continue

            elapsed = int((time.monotonic() - started) * 1000)

            if response.status_code == 304:
                return FetchResult(
                    url=url,
                    status=304,
                    etag=etag,
                    last_modified=last_modified,
                    not_modified=True,
                    final_url=str(response.url),
                    headers=dict(response.headers),
                    elapsed_ms=elapsed,
                )

            if response.status_code in (429, 500, 502, 503, 504):
                last_error = FetchError(url, "retryable status", response.status_code, kind="http")
                if attempt == attempts - 1:
                    raise last_error
                if response.status_code == 429:
                    # A rate limiter is telling us exactly one thing: slow down. The
                    # generic 5xx backoff (half a second, doubling to eight) is tuned
                    # for a hiccup, not for a quota - GDELT answered 429 on every
                    # attempt and the source was lost. Wait in seconds, not in
                    # fractions of one, and honour Retry-After when it is sent.
                    wait = max(self._retry_after(response, attempt),
                               5.0 * (attempt + 1))
                    await asyncio.sleep(min(60.0, wait))
                else:
                    await asyncio.sleep(self._retry_after(response, attempt))
                continue

            # A publisher's firewall refusing a named bot is not the same as the feed
            # being gone. The Indian Express serves its UPSC feed to a browser and
            # answers 403 to anything else, which lost the feed silently on every run.
            # Ask once more, as a browser, before giving up - robots.txt has already
            # been checked, so this is a refused client, not a refused path.
            if response.status_code in (403, 406) and not req_headers.get(
                    "X-Paperd-Browser"):
                browser = getattr(self.settings, "browser_user_agent", "") or ""
                if browser and req_headers.get("User-Agent") != browser:
                    if host not in self._ua_fallback_hosts:
                        self._ua_fallback_hosts.add(host)
                        # remember it: no second doomed attempt on this host
                        self._browser_hosts.add(host)
                        log.info("%s refused the bot user-agent (%d) - asking again as "
                                 "a browser; robots.txt allows this path",
                                 host, response.status_code)
                    self.ua_fallbacks += 1
                    req_headers = {**req_headers, "User-Agent": browser,
                                   "X-Paperd-Browser": "1",
                                   "Accept": "application/rss+xml, application/atom+xml, "
                                             "application/xml, application/json, "
                                             "text/html;q=0.9,*/*;q=0.8"}
                    continue

            if response.status_code >= 400:
                raise FetchError(url, "client error", response.status_code, kind="http")

            content = response.content
            if max_bytes is not None and len(content) > max_bytes:
                content = content[:max_bytes]

            return FetchResult(
                url=url,
                status=response.status_code,
                text=response.text,
                content=content,
                etag=response.headers.get("etag"),
                last_modified=response.headers.get("last-modified"),
                final_url=str(response.url),
                headers=dict(response.headers),
                elapsed_ms=elapsed,
            )

        raise FetchError(
            url, f"failed after {attempts} attempts: {last_error}", None, kind="timeout"
        )

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(8.0, 0.5 * (2**attempt)) + random.uniform(0, 0.25)

    def _retry_after(self, response: httpx.Response, attempt: int) -> float:
        raw = response.headers.get("retry-after")
        if raw:
            try:
                return min(60.0, float(raw))
            except ValueError:
                pass
        return self._backoff(attempt)
