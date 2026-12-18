"""Engine/session factory. SQLite gets WAL + foreign keys; Postgres needs nothing special."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from paperd.store.models import Base
from paperd.settings import settings

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def _prepare_sqlite(url: str) -> None:
    if not url.startswith("sqlite"):
        return
    path = url.split("///", 1)[-1]
    if path and path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def get_engine(url: str | None = None, echo: bool = False) -> Engine:
    global _engine, _factory
    url = url or settings.database_url
    if _engine is not None and str(_engine.url) == url:
        return _engine

    _prepare_sqlite(url)
    kwargs: dict[str, object] = {"echo": echo, "future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"timeout": 30, "check_same_thread": False}

    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - driver hook
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()

    _engine = engine
    _factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return engine


def init_db(url: str | None = None, drop: bool = False) -> Engine:
    engine = get_engine(url)
    if drop:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    return engine


def get_session(url: str | None = None) -> Session:
    get_engine(url)
    assert _factory is not None
    return _factory()


@contextlib.contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = get_session(url)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_state() -> None:
    """Testing hook: forget the cached engine/factory."""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None


__all__ = ["get_engine", "get_session", "init_db", "session_scope", "reset_state", "os"]
