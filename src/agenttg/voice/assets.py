"""Per-user generated voice assets (WAV files + metadata)."""
from __future__ import annotations

import asyncio
import io
import time
import uuid
import wave
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_assets (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    text TEXT NOT NULL,
    model TEXT NOT NULL,
    voice TEXT NOT NULL,
    size INTEGER NOT NULL,
    duration REAL NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voice_assets_user ON voice_assets (user_id, created);
"""


def _duration(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            return round(wav.getnframes() / wav.getframerate(), 2)
    except Exception:
        return 0.0


class VoiceAssetStore:
    def __init__(self, db_path: str | Path, files_dir: str | Path) -> None:
        self._db = str(db_path)
        self._dir = Path(files_dir)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        self._dir.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def add(self, user_id: int, data: bytes, text: str, model: str, voice: str) -> dict:
        asset_id = uuid.uuid4().hex
        filename = f"{asset_id}.wav"
        path = self._dir / filename
        await asyncio.to_thread(path.write_bytes, data)
        duration = _duration(data)
        created = time.time()
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT INTO voice_assets (id, user_id, filename, text, model, voice, size, duration, created) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (asset_id, user_id, filename, text, model, voice, len(data), duration, created),
            )
            await db.commit()
        await self.prune(user_id)
        return {
            "id": asset_id, "filename": filename, "text": text, "model": model,
            "voice": voice, "size": len(data), "duration": duration, "created": created,
        }

    async def list(self, user_id: int, limit: int = 20) -> list[dict]:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename, text, model, voice, size, duration, created "
                "FROM voice_assets WHERE user_id=? ORDER BY created DESC LIMIT ?",
                (user_id, limit),
            ) as cur:
                rows = await cur.fetchall()
        return [
            {
                "id": r[0], "filename": r[1], "text": r[2], "model": r[3], "voice": r[4],
                "size": r[5], "duration": r[6], "created": r[7],
            }
            for r in rows
        ]

    async def get(self, user_id: int, asset_id: str) -> dict | None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename, text, model, voice, size, duration, created "
                "FROM voice_assets WHERE id=? AND user_id=?",
                (asset_id, user_id),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0], "filename": row[1], "text": row[2], "model": row[3], "voice": row[4],
            "size": row[5], "duration": row[6], "created": row[7],
            "path": self._dir / row[1],
        }

    async def delete(self, user_id: int, asset_id: str) -> bool:
        row = await self.get(user_id, asset_id)
        if not row:
            return False
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("DELETE FROM voice_assets WHERE id=? AND user_id=?", (asset_id, user_id))
            await db.commit()
        try:
            Path(row["path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return True

    async def delete_all(self, user_id: int) -> int:
        """حذف همهٔ دارایی‌های صوتی کاربر (دیتابیس + فایل‌ها)؛ تعداد حذف‌شده را برمی‌گرداند."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT filename FROM voice_assets WHERE user_id=?", (int(user_id),)
            ) as cur:
                filenames = [r[0] for r in await cur.fetchall()]
            cur = await db.execute(
                "DELETE FROM voice_assets WHERE user_id=?", (int(user_id),)
            )
            await db.commit()
        for filename in filenames:
            try:
                (self._dir / filename).unlink(missing_ok=True)
            except OSError:
                pass
        return int(cur.rowcount or 0)

    async def prune(self, user_id: int, keep: int = 20) -> int:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename FROM voice_assets WHERE user_id=? ORDER BY created DESC LIMIT -1 OFFSET ?",
                (user_id, keep),
            ) as cur:
                old = await cur.fetchall()
            for asset_id, filename in old:
                await db.execute("DELETE FROM voice_assets WHERE id=?", (asset_id,))
                try:
                    (self._dir / filename).unlink(missing_ok=True)
                except OSError:
                    pass
            await db.commit()
        return len(old)
