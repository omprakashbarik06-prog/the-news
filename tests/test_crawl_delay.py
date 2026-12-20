"""A publisher may ask for any spacing it likes, and this pipeline takes it.

There is no ceiling. A host that asks for an hour between requests is waited on for an
hour. That is the operator's instruction, and it is the polite reading of robots.txt:
the alternative - skipping the host - is faster and is not what was asked for.

The cost is real and is recorded here so it is not rediscovered the hard way: one host
asking for 3600 s once stalled a whole ingest from 13:22 to 14:21, 59 minutes with
nothing written in the log. The pipeline looked hung and was not. The workflow's timeout
is 90 minutes because of it, and the delay is now logged when it is a long one so a
sleeping run and a hung one can be told apart.
"""

from __future__ import annotations

import asyncio
import tempfile

from paperd.ingest.fetch import _HostPacer
from paperd.ingest.robots import RobotsCache


class _Resp:
    def __init__(self, text: str) -> None:
        self.text = text
        self.status = 200


class _Fetcher:
    def __init__(self, text: str) -> None:
        self._text = text

    async def get(self, url: str, **kw) -> _Resp:
        return _Resp(self._text)


def _allow(robots: str):
    async def go():
        with tempfile.TemporaryDirectory() as cache:
            return await RobotsCache(cache, "Bot/1").allow(
                _Fetcher(robots), "https://example.invalid/x")
    return asyncio.run(go())


def test_a_long_crawl_delay_is_honoured_not_refused():
    """An hour is an hour. The host is not skipped for asking."""
    allowed, delay = _allow("User-agent: *\nCrawl-delay: 3600\n")
    assert allowed is True, "the host must not be skipped for asking for a long delay"
    assert delay == 3600.0


def test_a_short_crawl_delay_is_passed_through():
    allowed, delay = _allow("User-agent: *\nCrawl-delay: 5\n")
    assert allowed is True
    assert delay == 5.0


def test_no_crawl_delay_means_none():
    allowed, delay = _allow("User-agent: *\nAllow: /\n")
    assert allowed is True
    assert delay is None


def test_the_pacer_waits_the_whole_delay_it_is_given():
    """Nothing clamps it. A one-second delay waits about a second; that is the proof."""
    async def go():
        pacer = _HostPacer(0.0)
        loop = asyncio.get_running_loop()
        start = loop.time()
        await pacer.wait("h.example", delay=1.0)      # first call: no wait
        await pacer.wait("h.example", delay=1.0)      # second call: waits ~1 s
        return loop.time() - start

    elapsed = asyncio.run(go())
    assert 0.9 <= elapsed < 3.0, f"waited {elapsed:.2f}s for a 1 s delay"
