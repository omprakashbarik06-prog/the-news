"""Tiny JSON-on-disk cache.

Used for Google News link resolution, which costs two HTTP round trips per item.
Publisher URLs never change, so caching them makes re-runs and backfills cheap
and keeps the aggregator's servers quiet. Deliberately not a database table:
it is disposable state, safe to delete, and must not bloat the ingest schema.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class JsonCache:
    def __init__(self, path: str | Path, max_entries: int = 20000) -> None:
        self.path = Path(path)
        self.max_entries = max_entries
        self._data: dict[str, Any] = {}
        self._dirty = False
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    self._data = loaded
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def get(self, key: str) -> Any | None:
        return self._data.get(key)

    def put(self, key: str, value: Any) -> None:
        self._data[key] = value
        self._dirty = True

    def flush(self) -> None:
        if not self._dirty:
            return
        if len(self._data) > self.max_entries:
            # Drop the oldest quarter; dict order is insertion order.
            for key in list(self._data)[: len(self._data) - self.max_entries]:
                self._data.pop(key, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(self.path.parent), delete=False, suffix=".tmp"
        )
        try:
            json.dump(self._data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
        os.replace(handle.name, self.path)
        self._dirty = False

    def __len__(self) -> int:
        return len(self._data)
