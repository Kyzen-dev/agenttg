"""Cross-process approval registry (SQLite): MCP server waits, main app resolves."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    params TEXT NOT NULL,
    actor_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    approver_id INTEGER,
    created_at REAL NOT NULL
);
"""


class ApprovalManager:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def request(self, action: str, params: dict, actor_id: int) -> int:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            import json

            cur = await db.execute(
                "INSERT INTO approvals (action, params, actor_id, created_at) VALUES (?,?,?,?)",
                (action, json.dumps(params, ensure_ascii=False), actor_id, time.time()),
            )
            await db.commit()
            return cur.lastrowid

    async def resolve(self, approval_id: int, approved: bool, approver_id: int) -> bool:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute(
                "UPDATE approvals SET status=?, approver_id=? WHERE id=? AND status='pending'",
                ("approved" if approved else "denied", approver_id, approval_id),
            )
            await db.commit()
            return cur.rowcount == 1

    async def status(self, approval_id: int) -> str:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute("SELECT status FROM approvals WHERE id=?", (approval_id,)) as cur:
                row = await cur.fetchone()
        return row[0] if row else "expired"

    async def approver(self, approval_id: int) -> int | None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute("SELECT approver_id FROM approvals WHERE id=?", (approval_id,)) as cur:
                row = await cur.fetchone()
        return row[0] if row else None

    async def expire_pending(self) -> int:
        """On startup, requests from a previous process can no longer be approved."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("UPDATE approvals SET status='expired' WHERE status='pending'")
            await db.commit()
            return cur.rowcount

    async def prune(self, days: int = 7) -> int:
        cutoff = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM approvals WHERE created_at < ?", (cutoff,))
            await db.commit()
            return cur.rowcount

    async def wait(self, approval_id: int, timeout: float = 120, poll: float = 0.5) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = await self.status(approval_id)
            if status == "approved":
                return True
            if status in ("denied", "expired"):
                return False
            await asyncio.sleep(poll)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "UPDATE approvals SET status='expired' WHERE id=? AND status='pending'", (approval_id,)
            )
            await db.commit()
        return False
