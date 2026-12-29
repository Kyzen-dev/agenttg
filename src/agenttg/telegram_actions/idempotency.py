"""Idempotency key registry for telegram-actions (SQLite, cross-restart)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS action_idempotency (
    key TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    ts REAL NOT NULL
);
"""


class IdempotencyStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def seen(self, key: str) -> bool:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute("SELECT 1 FROM action_idempotency WHERE key=?", (key,)) as cur:
                return await cur.fetchone() is not None

    async def remember(self, key: str, action: str) -> None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT OR REPLACE INTO action_idempotency (key, action, ts) VALUES (?,?,?)",
                (key, action, time.time()),
            )
            await db.commit()

    async def prune(self, days: int = 2) -> int:
        cutoff = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM action_idempotency WHERE ts < ?", (cutoff,))
            await db.commit()
            return cur.rowcount
