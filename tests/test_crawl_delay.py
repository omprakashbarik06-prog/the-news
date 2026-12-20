"""A Crawl-delay must never put the run to sleep for an hour."""
import asyncio
import sys
sys.path.insert(0, "src")

from paperd.ingest.fetch import _HostPacer
from paperd.ingest.robots import MAX_CRAWL_DELAY


def test_max_crawl_delay_is_a_minute():
    assert MAX_CRAWL_DELAY == 60.0


def test_the_pacer_clamps_an_absurd_delay():
    """Even if a delay gets through, the pacer may not sleep an hour."""
    pacer = _HostPacer(0.0)

    async def go():
        # an hour-long delay must return promptly, not sleep
        loop = asyncio.get_running_loop()
        start = loop.time()
        await pacer.wait("example.com", delay=3600.0)
        return loop.time() - start

    elapsed = asyncio.run(go())
    assert elapsed < 2.0, f"the pacer slept {elapsed:.0f}s on a 3600s delay"


def test_a_host_asking_for_an_hour_is_skipped():
    """The robots module refuses it rather than pretending to honour it."""
    from paperd.ingest.robots import RobotsCache

    class FakeFetcher:
        async def get(self, url, **kw):
            class R:
                text = "User-agent: *\nCrawl-delay: 3600\n"
                status = 200
            return R()

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        cache = RobotsCache(tmp, "TheNewsBot/0.1")
        allowed, delay = asyncio.run(cache.allow(FakeFetcher(), "https://slow.example/a"))
        assert allowed is False, "a host asking for an hour must be skipped"
        assert delay is None
