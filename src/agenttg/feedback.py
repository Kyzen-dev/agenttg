"""ذخیرهٔ بازخورد 👍/👎 کاربران روی پاسخ‌های دستیار (حلقهٔ کیفیت محصول)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    positive INTEGER NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_ts ON feedback (ts);
"""


class FeedbackStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def record(self, user_id: int, chat_id: int, positive: bool) -> None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT INTO feedback (user_id, chat_id, positive, ts) VALUES (?,?,?,?)",
                (int(user_id or 0), int(chat_id or 0), 1 if positive else 0, time.time()),
            )
            await db.commit()

    async def stats(self, recent_limit: int = 5) -> dict:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT positive, COUNT(*) FROM feedback GROUP BY positive"
            ) as cur:
                counts = dict(await cur.fetchall())
            async with db.execute(
                "SELECT user_id, positive, ts FROM feedback ORDER BY id DESC LIMIT ?",
                (int(recent_limit),),
            ) as cur:
                recent_rows = await cur.fetchall()
        return {
            "up": int(counts.get(1, 0)),
            "down": int(counts.get(0, 0)),
            "recent": [
                {"user_id": r[0], "positive": bool(r[1]), "ts": r[2]} for r in recent_rows
            ],
        }

    async def delete_user(self, user_id: int) -> int:
        """حذف بازخوردهای یک کاربر (برای حذف حساب/داده)."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM feedback WHERE user_id=?", (int(user_id),))
            await db.commit()
            return int(cur.rowcount or 0)

    async def user_counts(self, user_id: int, days: int = 7) -> dict:
        since = time.time() - days * 86400
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT positive, COUNT(*) FROM feedback WHERE user_id=? AND ts>=? GROUP BY positive",
                (int(user_id), since),
            ) as cur:
                counts = dict(await cur.fetchall())
        return {"up": int(counts.get(1, 0)), "down": int(counts.get(0, 0))}
