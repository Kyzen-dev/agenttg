"""Local message journal: Bot API cannot read history, so we journal group messages."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    user_name TEXT NOT NULL,
    text TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages (chat_id, ts);
"""


class MessageJournal:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.executescript(_SCHEMA)
            await db.commit()

    async def record(self, chat_id: int, message_id: int, user_name: str, text: str, ts: float | None = None) -> None:
        async with aiosqlite.connect(self._db) as db:
            await db.execute(
                "INSERT OR REPLACE INTO messages (chat_id, message_id, user_name, text, ts) VALUES (?,?,?,?,?)",
                (chat_id, message_id, user_name, text, ts or time.time()),
            )
            await db.commit()

    async def search(self, chat_id: int, query: str = "", hours: int = 24, limit: int = 20) -> list[dict]:
        since = time.time() - hours * 3600
        sql = "SELECT message_id, user_name, text, ts FROM messages WHERE chat_id=? AND ts>=?"
        params: list = [chat_id, since]
        if query:
            sql += " AND text LIKE ?"
            params.append(f"%{query}%")
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [
            {"message_id": r[0], "user_name": r[1], "text": r[2], "ts": r[3]}
            for r in rows
        ]

    async def stats_24h(self, chat_id: int) -> dict:
        since = time.time() - 86400
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT user_name, COUNT(*) FROM messages WHERE chat_id=? AND ts>=? GROUP BY user_name ORDER BY COUNT(*) DESC",
                (chat_id, since),
            ) as cur:
                rows = await cur.fetchall()
        return {
            "count": sum(r[1] for r in rows),
            "unique_users": len(rows),
            "top_users": [(r[0], r[1]) for r in rows],
        }
