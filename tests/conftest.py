from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from paperd.contracts import SourceSpec

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def read_fixture():
    def _read(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")
    return _read


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Never let a test read or write the repository's cache directory.

    The robots.txt cache is per-domain and shared on disk, so without this a test
    can pass or fail depending on what an earlier run cached.
    """
    monkeypatch.setenv("PAPERD_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def db_url(tmp_path):
    from paperd.store import db as dbsession

    url = f"sqlite+pysqlite:///{tmp_path / 'test.db'}"
    dbsession.reset_state()
    dbsession.init_db(url)
    yield url
    dbsession.reset_state()


@pytest.fixture
def hindu_source() -> SourceSpec:
    return SourceSpec(
        key="test-hindu",
        name="The Hindu - Odisha (test)",
        kind="rss",
        url="https://www.thehindu.com/news/national/odisha/feeder/default.rss",
        publisher="The Hindu",
        section="odisha",
        weight=1.5,
    )


@pytest.fixture
def substack_source() -> SourceSpec:
    return SourceSpec(
        key="test-substack",
        name="Anticipating the Unintended (test)",
        kind="substack",
        url="https://example.substack.com/feed",
        publisher="Anticipating the Unintended",
        section="opinion",
        preserve_body=True,
    )


def make_fetcher(handler, **settings_overrides):
    """Build a real Fetcher whose transport is a MockTransport."""
    from paperd.ingest.fetch import Fetcher
    from paperd.settings import Settings

    settings = Settings(
        per_host_delay=0.0,
        request_timeout=5.0,
        max_retries=1,
        **settings_overrides,
    )
    return Fetcher(settings=settings, transport=httpx.MockTransport(handler)), settings
