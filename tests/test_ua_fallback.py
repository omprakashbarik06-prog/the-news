"""A host that refuses the bot user-agent is asked as a browser, and then remembered.

Substack publications that block bots answer 403 to TheNewsBot and 200 to a browser.
All eight that did so on the 22 December run finished `status=ok`, so nothing was lost -
but each one paid twice for every page: the feed, then every article. With the two-second
per-host courtesy delay that is the difference between one minute and two for a
publication with twenty stories.
"""

from __future__ import annotations

import asyncio

import httpx

from paperd.ingest.fetch import Fetcher
from paperd.settings import Settings


BOT = "TheNewsBot/0.1 (+https://example.invalid)"
BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0"


def _fetcher(tmp_path, seen: list[str]):
    def handler(request):
        seen.append(request.headers.get("user-agent", ""))
        if request.headers.get("user-agent", "") == BOT:
            return httpx.Response(403, text="blocked")
        return httpx.Response(200, text="<rss>ok</rss>")

    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path}/t.db",
                        cache_dir=tmp_path / "c", media_dir=tmp_path / "m",
                        user_agent=BOT, browser_user_agent=BROWSER,
                        per_host_delay=0.0, respect_robots=False)
    return Fetcher(settings, transport=httpx.MockTransport(handler))


def test_the_first_request_tries_the_bot_and_the_second_the_browser(tmp_path):
    seen: list[str] = []
    f = _fetcher(tmp_path, seen)
    r = asyncio.run(f.get("https://a.substack.com/feed", check_robots=False))
    assert r.status == 200
    assert seen == [BOT, BROWSER]
    assert f.ua_fallbacks == 1


def test_the_host_is_remembered_and_the_bot_is_not_asked_again(tmp_path):
    seen: list[str] = []
    f = _fetcher(tmp_path, seen)
    asyncio.run(f.get("https://a.substack.com/feed", check_robots=False))
    seen.clear()
    asyncio.run(f.get("https://a.substack.com/p/story", check_robots=False))
    assert seen == [BROWSER], "the doomed attempt must not be repeated"
    assert f.ua_fallbacks == 1, "one fallback, not one per request"


def test_another_host_still_starts_with_the_bot(tmp_path):
    seen: list[str] = []
    f = _fetcher(tmp_path, seen)
    asyncio.run(f.get("https://a.substack.com/feed", check_robots=False))
    seen.clear()
    asyncio.run(f.get("https://b.example.com/feed", check_robots=False))
    assert seen[0] == BOT, "the memory is per host, not global"
