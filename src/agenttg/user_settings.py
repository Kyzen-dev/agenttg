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


class UserSettingsStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA + _BLOCKED_SCHEMA)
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
                "SELECT voice_mode, tts_model, tts_voice, language, persona_name, persona_tone, briefing_enabled, model_spec "
                "FROM user_settings WHERE user_id=?",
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
        async with aiosqlite.connect(self._db) as db:
            await db.execute(
                "INSERT INTO user_settings "
                "(user_id, voice_mode, tts_model, tts_voice, language, persona_name, persona_tone, briefing_enabled, model_spec, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "voice_mode=COALESCE(excluded.voice_mode, user_settings.voice_mode), "
                "tts_model=COALESCE(excluded.tts_model, user_settings.tts_model), "
                "tts_voice=COALESCE(excluded.tts_voice, user_settings.tts_voice), "
                "language=COALESCE(excluded.language, user_settings.language), "
                "persona_name=COALESCE(excluded.persona_name, user_settings.persona_name), "
                "persona_tone=COALESCE(excluded.persona_tone, user_settings.persona_tone), "
                "briefing_enabled=COALESCE(excluded.briefing_enabled, user_settings.briefing_enabled), "
                "model_spec=COALESCE(excluded.model_spec, user_settings.model_spec), "
                "updated_at=excluded.updated_at",
                (
                    user_id,
                    values.get("voice_mode"),
                    values.get("tts_model"),
                    values.get("tts_voice"),
                    values.get("language"),
                    values.get("persona_name"),
                    values.get("persona_tone"),
                    values.get("briefing_enabled"),
                    values.get("model_spec"),
                    now,
                ),
            )
            await db.commit()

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
            await db.commit()
            return cur.rowcount == 1
