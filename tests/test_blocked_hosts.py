"""A publisher we have decided not to read is never asked.

undercurrentnews.com publishes a 60-second Crawl-delay and produced nothing in two full
runs - four minutes of the morning spent waiting for a trade paper that never made the
paper. It is not in config/sources.yaml: it arrives as an article URL resolved from
Google News or GDELT, so removing a feed cannot stop it. The refusal has to be by host.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from paperd.ingest.fetch import FetchError, Fetcher
from paperd.settings import Settings


def _fetcher(tmp_path, blocked=("undercurrentnews.com", "eyeonannapolis.net")):
    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path}/t.db",
                        cache_dir=tmp_path / "c", media_dir=tmp_path / "m",
                        blocked_hosts=blocked)
    # a transport that would fail loudly if a request were ever made
    def boom(request):
        raise AssertionError(f"a request was sent to {request.url}")
    return Fetcher(settings, transport=httpx.MockTransport(boom))


@pytest.mark.parametrize("url", [
    "https://www.undercurrentnews.com/2026/12/22/story/",
    "https://undercurrentnews.com/a",
    "http://news.undercurrentnews.com/a",
    "https://www.eyeonannapolis.net/2026/12/22/story/",
    "https://eyeonannapolis.net/a",
])
def test_a_blocked_host_is_never_contacted(tmp_path, url):
    fetcher = _fetcher(tmp_path)
    with pytest.raises(FetchError) as caught:
        asyncio.run(fetcher.get(url))
    assert caught.value.kind == "blocked"
    assert fetcher.blocked_by_policy == 1


def test_an_unblocked_host_still_works(tmp_path):
    def ok(request):
        return httpx.Response(200, text="<html>fine</html>")

    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path}/t.db",
                        cache_dir=tmp_path / "c", media_dir=tmp_path / "m",
                        blocked_hosts=("undercurrentnews.com",))
    fetcher = Fetcher(settings, transport=httpx.MockTransport(ok))
    result = asyncio.run(fetcher.get("https://example.invalid/a", check_robots=False))
    assert result.status == 200


def test_the_default_blocks_the_hosts_that_cost_the_morning_time():
    """Both were found the same way: a Crawl-delay line in the log, and no copy."""
    hosts = Settings().blocked_hosts
    assert "undercurrentnews.com" in hosts        # 60 s
    assert "eyeonannapolis.net" in hosts          # 100 s


def test_a_lookalike_domain_is_not_blocked_by_a_substring_match(tmp_path):
    """notundercurrentnews.com is a different publisher and must still be fetched."""
    def ok(request):
        return httpx.Response(200, text="ok")

    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path}/t.db",
                        cache_dir=tmp_path / "c", media_dir=tmp_path / "m",
                        blocked_hosts=("undercurrentnews.com",))
    fetcher = Fetcher(settings, transport=httpx.MockTransport(ok))
    assert asyncio.run(
        fetcher.get("https://notundercurrentnews.com/a", check_robots=False)
    ).status == 200


def test_the_report_names_the_refusals():
    from paperd.contracts import RunReport

    assert "blocked-hosts=3" in RunReport(blocked_by_policy=3).summary()
    assert "blocked-hosts" not in RunReport().summary()
