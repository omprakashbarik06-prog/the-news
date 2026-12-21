"""A URL that redirects to itself must cost one article, not the run.

An ingest run died with httpx.TooManyRedirects at the body-fetch stage. Two things were
wrong. The fetcher caught ConnectError, timeouts and protocol errors but not
TooManyRedirects, so a loop escaped as a raw httpx exception. And the body pass gathered
every URL with asyncio.gather, which re-raises the first exception it sees - so one
misbehaving CDN took the other 200 sources with it.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from paperd.ingest.fetch import FetchError, Fetcher


class _LoopingClient:
    """Redirects forever, exactly as a http/https loop does."""

    async def get(self, url, **kwargs):
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.")

    async def head(self, url, **kwargs):
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.")

    async def aclose(self):
        return None


def _fetcher(tmp_path):
    from paperd.settings import Settings

    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path}/t.db",
                        cache_dir=tmp_path / "cache", media_dir=tmp_path / "media")
    return Fetcher(settings, client=_LoopingClient())


def test_a_redirect_loop_is_a_fetch_error_not_a_crash(tmp_path):
    fetcher = _fetcher(tmp_path)
    with pytest.raises(FetchError) as caught:
        asyncio.run(fetcher.get("https://example.invalid/loop"))
    assert "redirect" in str(caught.value).lower() or "loop" in str(caught.value).lower()


def test_the_error_is_labelled_so_it_can_be_grepped(tmp_path):
    fetcher = _fetcher(tmp_path)
    with pytest.raises(FetchError) as caught:
        asyncio.run(fetcher.get("https://example.invalid/loop"))
    assert caught.value.kind == "redirect"
