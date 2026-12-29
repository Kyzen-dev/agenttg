"""Per-user chat aliases: human names for numeric Telegram IDs."""
from __future__ import annotations

from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_aliases (
    user_id INTEGER NOT NULL,
    alias TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    title TEXT DEFAULT '',
    PRIMARY KEY (user_id, alias)
);
"""


def normalize(alias: str) -> str:
    return (alias or "").strip().lstrip("@").lower()


class AliasStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def set(self, user_id: int, alias: str, chat_id: int, title: str = "") -> None:
        key = normalize(alias)
        if not key:
            raise ValueError("alias خالی است")
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT INTO chat_aliases (user_id, alias, chat_id, title) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id, alias) DO UPDATE SET chat_id=excluded.chat_id, title=excluded.title",
                (user_id, key, chat_id, title),
            )
            await db.commit()

    async def get(self, user_id: int, alias: str) -> dict | None:
        key = normalize(alias)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT chat_id, title FROM chat_aliases WHERE user_id=? AND alias=?",
                (user_id, key),
            ) as cur:
                row = await cur.fetchone()
        return {"chat_id": int(row[0]), "title": row[1] or ""} if row else None

    async def list(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT alias, chat_id, title FROM chat_aliases WHERE user_id=? ORDER BY alias",
                (user_id,),
            ) as cur:
                rows = await cur.fetchall()
        return [{"alias": r[0], "chat_id": r[1], "title": r[2]} for r in rows]

    async def delete(self, user_id: int, alias: str) -> bool:
        key = normalize(alias)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute(
                "DELETE FROM chat_aliases WHERE user_id=? AND alias=?", (user_id, key)
            )
            await db.commit()
            return cur.rowcount == 1
