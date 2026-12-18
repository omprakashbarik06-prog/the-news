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


def _add_missing_columns(engine: Engine) -> None:
    """Additive migration for a column introduced after a database was created.

    create_all() never alters an existing table, so a new column would otherwise
    mean dropping the database. Only nullable columns are handled, which is all
    this schema adds.
    """
    from sqlalchemy import inspect, text

    wanted = {
        "articles": {"story_id": "INTEGER"},
        "stories": {
            "entities": "JSON",
            "novelty": "VARCHAR(16)",
            "novelty_score": "FLOAT",
            "novelty_why": "TEXT",
            "previous_story_id": "INTEGER",
        },
        "plan_slots": {
            "copy_text": "TEXT",
            "copy_words": "INTEGER",
            "copy_dateline": "VARCHAR(64)",
            "copy_byline": "VARCHAR(200)",
            "copy_credit": "VARCHAR(64)",
            "cut_notes": "JSON",
        },
    }
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table_name, columns in wanted.items():
            if table_name not in existing_tables:
                continue
            have = {c["name"] for c in inspector.get_columns(table_name)}
            for column, ddl in columns.items():
                if column not in have:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column} {ddl}"))


def init_db(url: str | None = None, drop: bool = False) -> Engine:
    engine = get_engine(url)
    if drop:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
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
