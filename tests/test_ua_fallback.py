"""A publisher's firewall refusing a bot is not the feed being gone.

The Indian Express serves its UPSC Essentials feed to a browser and answers 403 to
anything else. The pipeline identified itself honestly, got 403, and lost that feed on
every run - reported as "client error status=403", which reads like a broken URL. The
URL is fine; the client was refused.

robots.txt has already been checked before the request goes out, so this is a refused
client and not a refused path. Asking once more as a browser is the smallest honest
thing that works; the source still fails if that is refused too.
"""

from __future__ import annotations

import asyncio

import httpx

from paperd.ingest.fetch import Fetcher
from paperd.settings import Settings

BOT = "TheNewsBot/0.1 (+https://example.invalid)"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/121 Safari/537.36"


def _fetcher(handler) -> Fetcher:
    settings = Settings(user_agent=BOT, browser_user_agent=BROWSER,
                        respect_robots=False, max_retries=3, per_host_delay=0.0)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Fetcher(settings=settings, client=client)


def test_a_refused_bot_is_retried_as_a_browser():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ua = request.headers.get("User-Agent", "")
        seen.append(ua)
        if ua == BOT:
            return httpx.Response(403, text="forbidden")
        return httpx.Response(200, text="<rss><channel><title>ok</title></channel></rss>")

    async def go():
        fetcher = _fetcher(handler)
        try:
            result = await fetcher.get("https://example.invalid/feed/")
            return result, fetcher.ua_fallbacks
        finally:
            await fetcher.aclose()

    result, fallbacks = asyncio.run(go())
    assert result.status == 200
    assert fallbacks == 1
    assert seen[0] == BOT, "the bot identifies itself first"
    assert seen[1] == BROWSER, "and asks again as a browser only after a refusal"


def test_a_404_is_not_retried_as_a_browser():
    """Only a refusal. A missing feed is missing whoever asks."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("User-Agent", ""))
        return httpx.Response(404, text="not found")

    async def go():
        fetcher = _fetcher(handler)
        try:
            await fetcher.get("https://example.invalid/gone/")
        except Exception as exc:            # noqa: BLE001 - the point is that it raises
            return exc, fetcher.ua_fallbacks, len(seen)
        finally:
            await fetcher.aclose()

    exc, fallbacks, calls = asyncio.run(go())
    assert fallbacks == 0
    assert calls == 1, f"asked {calls} times for a 404"


def test_the_retry_can_be_switched_off():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    async def go():
        settings = Settings(user_agent=BOT, browser_user_agent="",
                            respect_robots=False, max_retries=1, per_host_delay=0.0)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        fetcher = Fetcher(settings=settings, client=client)
        try:
            await fetcher.get("https://example.invalid/feed/")
        except Exception:                   # noqa: BLE001
            return fetcher.ua_fallbacks
        finally:
            await fetcher.aclose()

    assert asyncio.run(go()) == 0
