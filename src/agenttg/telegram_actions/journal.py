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
    user_id INTEGER DEFAULT 0,
    kind TEXT DEFAULT 'text',
    meta TEXT DEFAULT '',
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages (chat_id, ts);
"""

_MEDIA_KINDS = ("photo", "video", "document", "voice", "audio", "animation", "sticker")


class MessageJournal:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            async with db.execute("PRAGMA table_info(messages)") as cur:
                columns = {row[1] for row in await cur.fetchall()}
            for column, default in (("user_id", "INTEGER DEFAULT 0"), ("kind", "TEXT DEFAULT 'text'"), ("meta", "TEXT DEFAULT ''")):
                if column not in columns:
                    try:
                        await db.execute(f"ALTER TABLE messages ADD COLUMN {column} {default}")
                    except Exception as exc:
                        if "duplicate column" not in str(exc).lower():
                            raise
            await db.commit()

    async def record(
        self, chat_id: int, message_id: int, user_name: str, text: str,
        ts: float | None = None, user_id: int = 0, kind: str = "text", meta: str = "",
    ) -> None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT OR REPLACE INTO messages (chat_id, message_id, user_name, text, ts, user_id, kind, meta) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (chat_id, message_id, user_name, text, ts or time.time(), user_id, kind or "text", meta or ""),
            )
            await db.commit()

    async def get_message(self, chat_id: int, message_id: int) -> dict | None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT message_id, user_name, text, ts, user_id, kind, meta FROM messages "
                "WHERE chat_id=? AND message_id=?",
                (chat_id, message_id),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return None
        return {
            "message_id": row[0], "user_name": row[1], "text": row[2],
            "ts": row[3], "user_id": row[4], "kind": row[5], "meta": row[6],
        }

    async def recent_media(self, chat_id: int, limit: int = 10, hours: int = 168) -> list[dict]:
        since = time.time() - hours * 3600
        placeholders = ",".join("?" for _ in _MEDIA_KINDS)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                f"SELECT message_id, user_name, kind, meta, ts, text FROM messages "
                f"WHERE chat_id=? AND ts>=? AND kind IN ({placeholders}) ORDER BY ts DESC LIMIT ?",
                (chat_id, since, *_MEDIA_KINDS, limit),
            ) as cur:
                rows = await cur.fetchall()
        return [
            {"message_id": r[0], "user_name": r[1], "kind": r[2], "meta": r[3], "ts": r[4], "caption": r[5]}
            for r in rows
        ]

    async def search_users(self, chat_id: int, query: str, limit: int = 10) -> list[dict]:
        pattern = f"%{query.strip()}%"
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT user_id, user_name, COUNT(*) AS n FROM messages "
                "WHERE chat_id=? AND user_id!=0 AND user_name LIKE ? "
                "GROUP BY user_id, user_name ORDER BY n DESC LIMIT ?",
                (chat_id, pattern, limit),
            ) as cur:
                rows = await cur.fetchall()
        return [{"user_id": r[0], "name": r[1], "messages": r[2]} for r in rows]

    async def delete_user_messages(self, user_id: int) -> int:
        """حذف پیام‌های ژورنال‌شدهٔ یک کاربر در گروه‌ها (برای حذف حساب/داده)."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM messages WHERE user_id=?", (int(user_id),))
            await db.commit()
            return int(cur.rowcount or 0)

    async def prune(self, days: int = 30) -> int:
        cutoff = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM messages WHERE ts < ?", (cutoff,))
            await db.commit()
            return cur.rowcount

    async def search(self, chat_id: int, query: str = "", hours: int = 24, limit: int = 20) -> list[dict]:
        since = time.time() - hours * 3600
        sql = "SELECT message_id, user_name, text, ts FROM messages WHERE chat_id=? AND ts>=?"
        params: list = [chat_id, since]
        if query:
            sql += " AND text LIKE ?"
            params.append(f"%{query}%")
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [
            {"message_id": r[0], "user_name": r[1], "text": r[2], "ts": r[3]}
            for r in rows
        ]

    async def stats_24h(self, chat_id: int) -> dict:
        return await self.stats(chat_id, days=1)

    async def stats(self, chat_id: int, days: int = 7) -> dict:
        """آمار بازه‌ای گروه: کل پیام‌ها، شرکت‌کنندگان، فعال‌ترین‌ها و شمارش رسانه‌ها."""
        since = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT user_name, COUNT(*) FROM messages WHERE chat_id=? AND ts>=? "
                "GROUP BY user_name ORDER BY COUNT(*) DESC",
                (chat_id, since),
            ) as cur:
                user_rows = await cur.fetchall()
            async with db.execute(
                "SELECT kind, COUNT(*) FROM messages WHERE chat_id=? AND ts>=? AND kind!='text' "
                "GROUP BY kind ORDER BY COUNT(*) DESC",
                (chat_id, since),
            ) as cur:
                media_rows = await cur.fetchall()
        return {
            "days": days,
            "count": sum(r[1] for r in user_rows),
            "unique_users": len(user_rows),
            "top_users": [(r[0], r[1]) for r in user_rows],
            "media": {r[0]: r[1] for r in media_rows},
        }
