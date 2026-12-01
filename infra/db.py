"""The SQLite database: one connection, writes committed in small batches."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yoyo import get_backend, read_migrations

MIGRATIONS = Path(__file__).parent / "migrations"
COMMIT_EVERY_SECONDS = 0.2


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dumps(value: Any) -> str:
    """JSON for a column. Pydantic models are dumped with their own encoder."""
    if hasattr(value, "model_dump_json"):
        return value.model_dump_json()
    return json.dumps(value, default=str)


class Database:
    """Everything runs on the event loop's thread, so one connection is enough and never contended.

    Writes are visible to reads straight away (same connection) and are committed together every 200 ms,
    which keeps a busy hunt from paying for a disk sync on every row.
    """

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        backend = get_backend(f"sqlite:///{path}")
        with backend.lock():
            backend.apply_migrations(backend.to_apply(read_migrations(str(MIGRATIONS))))

        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self._committer: asyncio.Task | None = None

    def start(self) -> None:
        self._committer = asyncio.create_task(self._commit_regularly())

    async def close(self) -> None:
        if self._committer:
            self._committer.cancel()
        self.commit()
        self.connection.close()

    async def _commit_regularly(self) -> None:
        while True:
            await asyncio.sleep(COMMIT_EVERY_SECONDS)
            self.commit()

    def commit(self) -> None:
        if self.connection.in_transaction:
            self.connection.commit()

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        return self.connection.execute(sql, params)

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        row = self.connection.execute(sql, params).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        return [dict(row) for row in self.connection.execute(sql, params).fetchall()]

    # Small settings (which assistant is selected...).
    def get_setting(self, key: str) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.commit()
