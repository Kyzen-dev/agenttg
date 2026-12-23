"""Per-user settings persisted in SQLite (survives restarts, unlike user_state)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

_FIELDS = (
    "voice_mode",
    "tts_model",
    "tts_voice",
    "language",
    "persona_name",
    "persona_tone",
    "briefing_enabled",
    "briefing_sections",
    "briefing_news_count",
    "briefing_city",
    "model_spec",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY,
    voice_mode TEXT,
    tts_model TEXT,
    tts_voice TEXT,
    language TEXT,
    persona_name TEXT,
    persona_tone TEXT,
    briefing_enabled TEXT,
    briefing_sections TEXT,
    briefing_news_count TEXT,
    briefing_city TEXT,
    model_spec TEXT,
    updated_at REAL NOT NULL
);
"""

_BLOCKED_SCHEMA = """
CREATE TABLE IF NOT EXISTS blocked_users (
    user_id INTEGER PRIMARY KEY,
    reason TEXT,
    ts REAL NOT NULL
);
"""

_KNOWN_SCHEMA = """
CREATE TABLE IF NOT EXISTS known_users (
    user_id INTEGER PRIMARY KEY,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL
);
"""


class UserSettingsStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA + _BLOCKED_SCHEMA + _KNOWN_SCHEMA)
            async with db.execute("PRAGMA table_info(user_settings)") as cur:
                columns = {row[1] for row in await cur.fetchall()}
            for column in _FIELDS:
                if column not in columns:
                    try:
                        await db.execute(f"ALTER TABLE user_settings ADD COLUMN {column} TEXT")
                    except Exception as exc:
                        if "duplicate column" not in str(exc).lower():
                            raise
            await db.commit()

    async def get(self, user_id: int) -> dict:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                f"SELECT {', '.join(_FIELDS)} FROM user_settings WHERE user_id=?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return {}
        return {key: value for key, value in zip(_FIELDS, row, strict=True) if value}

    async def set(self, user_id: int, **fields) -> None:
        allowed = set(_FIELDS)
        values = {k: v for k, v in fields.items() if k in allowed and v}
        if not values:
            return
        now = time.time()
        placeholders = ",".join("?" for _ in _FIELDS)
        updates = ", ".join(
            f"{col}=COALESCE(excluded.{col}, user_settings.{col})" for col in _FIELDS
        )
        async with aiosqlite.connect(self._db) as db:
            await db.execute(
                f"INSERT INTO user_settings (user_id, {', '.join(_FIELDS)}, updated_at) "
                f"VALUES (?,{placeholders},?) ON CONFLICT(user_id) DO UPDATE SET "
                f"{updates}, updated_at=excluded.updated_at",
                (user_id, *(values.get(col) for col in _FIELDS), now),
            )
            await db.commit()

    async def touch_user(self, user_id: int) -> None:
        """ثبت کاربری که در چت خصوصی با ربات تعامل داشته (برای ارسال Briefing روزانه)."""
        now = time.time()
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA busy_timeout=10000")
            await db.execute(
                "INSERT INTO known_users (user_id, first_seen, last_seen) VALUES (?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET last_seen=excluded.last_seen",
                (int(user_id), now, now),
            )
            await db.commit()

    async def list_known_users(self) -> list[int]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT user_id FROM known_users ORDER BY user_id") as cur:
                rows = await cur.fetchall()
        return [int(row[0]) for row in rows]

    async def known_user_stats(self) -> dict:
        """آمار فعالیت کاربران شناخته‌شده برای پنل مدیریت (کل، فعال ۲۴س/۷روز، تازه‌ها)."""
        now = time.time()
        day_ago = now - 86400
        week_ago = now - 7 * 86400
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT COUNT(*), "
                "COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0), "
                "COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0), "
                "COALESCE(SUM(CASE WHEN first_seen >= ? THEN 1 ELSE 0 END), 0) "
                "FROM known_users",
                (day_ago, week_ago, week_ago),
            ) as cur:
                row = await cur.fetchone()
        total, active_24h, active_7d, new_7d = row if row else (0, 0, 0, 0)
        return {
            "total": int(total or 0),
            "active_24h": int(active_24h or 0),
            "active_7d": int(active_7d or 0),
            "new_7d": int(new_7d or 0),
        }

    async def block(self, user_id: int, reason: str = "") -> None:
        async with aiosqlite.connect(self._db) as db:
            await db.execute(
                "INSERT INTO blocked_users (user_id, reason, ts) VALUES (?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET reason=excluded.reason, ts=excluded.ts",
                (int(user_id), (reason or "")[:200], time.time()),
            )
            await db.commit()

    async def unblock(self, user_id: int) -> bool:
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute("DELETE FROM blocked_users WHERE user_id=?", (int(user_id),))
            await db.commit()
            return cur.rowcount == 1

    async def is_blocked(self, user_id: int) -> bool:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT 1 FROM blocked_users WHERE user_id=?", (int(user_id),)
            ) as cur:
                return await cur.fetchone() is not None

    async def list_blocked(self, limit: int = 50) -> list[dict]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT user_id, reason, ts FROM blocked_users ORDER BY ts DESC LIMIT ?",
                (int(limit),),
            ) as cur:
                rows = await cur.fetchall()
        return [{"user_id": r[0], "reason": r[1] or "", "ts": r[2]} for r in rows]

    async def delete_user(self, user_id: int) -> bool:
        """حذف تنظیمات و وضعیت مسدودی کاربر (برای پاک‌سازی داده توسط ادمین)."""
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute("DELETE FROM user_settings WHERE user_id=?", (int(user_id),))
            await db.execute("DELETE FROM blocked_users WHERE user_id=?", (int(user_id),))
            await db.execute("DELETE FROM known_users WHERE user_id=?", (int(user_id),))
            await db.commit()
            return cur.rowcount == 1
