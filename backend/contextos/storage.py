"""Storage extension point plus in-memory and SQLite implementations.

These stores hold framework-level :class:`ContextItem` records keyed by a
project name. They are independent of the ContextOS server's PostgreSQL schema;
there is no adapter between the two yet.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

from contextos.types import ContextItem


@runtime_checkable
class ContextStore(Protocol):
    """Persists context items per project.

    ``add`` must return the stored item with ``id`` set. ``list_items`` returns
    items in insertion order. ``delete`` returns True when an item was removed.
    """

    def add(self, project: str, item: ContextItem) -> ContextItem: ...

    def list_items(self, project: str) -> list[ContextItem]: ...

    def delete(self, project: str, item_id: str) -> bool: ...


def _stamp(item: ContextItem) -> ContextItem:
    return ContextItem(
        kind=item.kind,
        title=item.title,
        content=item.content,
        base_score=item.base_score,
        updated_at=item.updated_at or datetime.now(timezone.utc),
        source=dict(item.source) if item.source else None,
        id=item.id or str(uuid.uuid4()),
    )


class InMemoryStore:
    """Process-local store, useful for tests and short-lived scripts."""

    def __init__(self) -> None:
        self._items: dict[str, list[ContextItem]] = {}
        self._lock = threading.Lock()

    def add(self, project: str, item: ContextItem) -> ContextItem:
        stored = _stamp(item)
        with self._lock:
            self._items.setdefault(project, []).append(stored)
        return stored

    def list_items(self, project: str) -> list[ContextItem]:
        with self._lock:
            return list(self._items.get(project, []))

    def delete(self, project: str, item_id: str) -> bool:
        with self._lock:
            items = self._items.get(project, [])
            for index, item in enumerate(items):
                if item.id == item_id:
                    del items[index]
                    return True
        return False


class SQLiteStore:
    """Single-file store using the standard-library ``sqlite3`` module.

    Pass ``":memory:"`` for a temporary database. Call :meth:`close` (or use the
    store as a context manager) to release the connection.
    """

    def __init__(self, path: str | Path = "contextos.db") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS context_items (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT NOT NULL UNIQUE,
                    project TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    base_score REAL NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    source TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_context_items_project ON context_items (project, seq)"
            )

    def add(self, project: str, item: ContextItem) -> ContextItem:
        stored = _stamp(item)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO context_items (id, project, kind, title, content, base_score, updated_at, source)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    stored.id,
                    project,
                    stored.kind,
                    stored.title,
                    stored.content,
                    stored.base_score,
                    stored.updated_at.isoformat(),
                    json.dumps(stored.source) if stored.source else None,
                ),
            )
        return stored

    def list_items(self, project: str) -> list[ContextItem]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, title, content, base_score, updated_at, source"
                " FROM context_items WHERE project = ? ORDER BY seq",
                (project,),
            ).fetchall()
        return [
            ContextItem(
                id=row[0],
                kind=row[1],
                title=row[2],
                content=row[3],
                base_score=row[4],
                updated_at=datetime.fromisoformat(row[5]),
                source=json.loads(row[6]) if row[6] else None,
            )
            for row in rows
        ]

    def delete(self, project: str, item_id: str) -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM context_items WHERE project = ? AND id = ?", (project, item_id)
            )
        return cursor.rowcount > 0

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
