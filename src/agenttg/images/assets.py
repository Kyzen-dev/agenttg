"""آرشیو تصاویر تولید/ویرایش‌شدهٔ هر کاربر (گالری استودیو تصویر)."""
from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS image_assets (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    prompt TEXT NOT NULL,
    genre TEXT NOT NULL DEFAULT '',
    light TEXT NOT NULL DEFAULT '',
    aspect TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'generate',
    size INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_image_assets_user ON image_assets (user_id, created);
"""


class ImageAssetStore:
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

    async def add(
        self,
        user_id: int,
        data: bytes,
        prompt: str,
        genre: str = "",
        light: str = "",
        aspect: str = "",
        kind: str = "generate",
    ) -> dict:
        asset_id = uuid.uuid4().hex
        filename = f"{asset_id}.png"
        path = self._dir / filename
        await asyncio.to_thread(path.write_bytes, data)
        created = time.time()
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "INSERT INTO image_assets (id, user_id, filename, prompt, genre, light, aspect, kind, size, created) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    asset_id,
                    int(user_id),
                    filename,
                    (prompt or "")[:500],
                    genre or "",
                    light or "",
                    aspect or "",
                    kind or "generate",
                    len(data),
                    created,
                ),
            )
            await db.commit()
        await self.prune(user_id)
        return {
            "id": asset_id,
            "filename": filename,
            "prompt": prompt,
            "genre": genre,
            "light": light,
            "aspect": aspect,
            "kind": kind,
            "size": len(data),
            "created": created,
        }

    async def list(self, user_id: int, limit: int = 20) -> list[dict]:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename, prompt, genre, light, aspect, kind, size, created "
                "FROM image_assets WHERE user_id=? ORDER BY created DESC LIMIT ?",
                (int(user_id), int(limit)),
            ) as cur:
                rows = await cur.fetchall()
        return [
            {
                "id": r[0],
                "filename": r[1],
                "prompt": r[2],
                "genre": r[3],
                "light": r[4],
                "aspect": r[5],
                "kind": r[6],
                "size": r[7],
                "created": r[8],
            }
            for r in rows
        ]

    async def get(self, user_id: int, asset_id: str) -> dict | None:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename, prompt, genre, light, aspect, kind, size, created "
                "FROM image_assets WHERE id=? AND user_id=?",
                (asset_id, int(user_id)),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "filename": row[1],
            "prompt": row[2],
            "genre": row[3],
            "light": row[4],
            "aspect": row[5],
            "kind": row[6],
            "size": row[7],
            "created": row[8],
            "path": self._dir / row[1],
        }

    async def delete(self, user_id: int, asset_id: str) -> bool:
        row = await self.get(user_id, asset_id)
        if not row:
            return False
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute(
                "DELETE FROM image_assets WHERE id=? AND user_id=?", (asset_id, int(user_id))
            )
            await db.commit()
        try:
            Path(row["path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return True

    async def delete_all(self, user_id: int) -> int:
        """حذف همهٔ تصاویر ذخیره‌شدهٔ کاربر (دیتابیس + فایل‌ها)؛ تعداد حذف‌شده را برمی‌گرداند."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT filename FROM image_assets WHERE user_id=?", (int(user_id),)
            ) as cur:
                filenames = [r[0] for r in await cur.fetchall()]
            cur = await db.execute(
                "DELETE FROM image_assets WHERE user_id=?", (int(user_id),)
            )
            await db.commit()
        for filename in filenames:
            try:
                (self._dir / filename).unlink(missing_ok=True)
            except OSError:
                pass
        return int(cur.rowcount or 0)

    async def prune(self, user_id: int, keep: int = 30) -> int:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT id, filename FROM image_assets WHERE user_id=? ORDER BY created DESC "
                "LIMIT -1 OFFSET ?",
                (int(user_id), int(keep)),
            ) as cur:
                old = await cur.fetchall()
            for asset_id, filename in old:
                await db.execute(
                    "DELETE FROM image_assets WHERE id=? AND user_id=?", (asset_id, int(user_id))
                )
                try:
                    (self._dir / filename).unlink(missing_ok=True)
                except OSError:
                    pass
            await db.commit()
        return len(old)
