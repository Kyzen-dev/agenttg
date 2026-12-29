"""Audit log for telegram actions (who / what / when / target / result / approver)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    result TEXT NOT NULL,
    approved_by INTEGER,
    params TEXT,
    ts REAL NOT NULL
);
"""


class AuditLog:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def record(self, actor_id: int, action: str, target: str, result: str, approved_by: int | None = None, params: str = "") -> None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT INTO audit (actor_id, action, target, result, approved_by, params, ts) VALUES (?,?,?,?,?,?,?)",
                (actor_id, action, target, result, approved_by, params, time.time()),
            )
            await db.commit()

    async def recent(self, limit: int = 20) -> list[dict]:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT actor_id, action, target, result, approved_by, params, ts FROM audit ORDER BY id DESC LIMIT ?",
                (limit,),
            ) as cur:
                rows = await cur.fetchall()
        return [
            {"actor_id": r[0], "action": r[1], "target": r[2], "result": r[3], "approved_by": r[4], "params": r[5], "ts": r[6]}
            for r in rows
        ]

    async def prune(self, days: int = 90) -> int:
        cutoff = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM audit WHERE ts < ?", (cutoff,))
            await db.commit()
            return cur.rowcount
