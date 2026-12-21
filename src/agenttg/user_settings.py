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
    updated_at REAL NOT NULL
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
            await db.executescript(_SCHEMA)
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
                "SELECT voice_mode, tts_model, tts_voice, language, persona_name, persona_tone, briefing_enabled "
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
                "(user_id, voice_mode, tts_model, tts_voice, language, persona_name, persona_tone, briefing_enabled, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "voice_mode=COALESCE(excluded.voice_mode, user_settings.voice_mode), "
                "tts_model=COALESCE(excluded.tts_model, user_settings.tts_model), "
                "tts_voice=COALESCE(excluded.tts_voice, user_settings.tts_voice), "
                "language=COALESCE(excluded.language, user_settings.language), "
                "persona_name=COALESCE(excluded.persona_name, user_settings.persona_name), "
                "persona_tone=COALESCE(excluded.persona_tone, user_settings.persona_tone), "
                "briefing_enabled=COALESCE(excluded.briefing_enabled, user_settings.briefing_enabled), "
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
                    now,
                ),
            )
            await db.commit()
