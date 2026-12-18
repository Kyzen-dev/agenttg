"""SQLite-backed document chunks scoped by user."""
from __future__ import annotations

import re
import time
from pathlib import Path

import aiosqlite


def documents_db_path(settings) -> Path:
    return Path(settings.db.sqlite_path).parent / "documents.db"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_user ON chunks (user_id);
CREATE INDEX IF NOT EXISTS idx_docs_user ON documents (user_id);
"""


class DocumentStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def add(self, user_id: int, name: str, pages: list[tuple[int, str]]) -> int:
        from agenttg.docs.extract import split_chunks

        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute(
                "INSERT INTO documents (user_id, name, created_at) VALUES (?,?,?)",
                (user_id, name, time.time()),
            )
            doc_id = cur.lastrowid
            for page, text in pages:
                for chunk in split_chunks(text):
                    await db.execute(
                        "INSERT INTO chunks (doc_id, user_id, page, text) VALUES (?,?,?,?)",
                        (doc_id, user_id, page, chunk),
                    )
            await db.commit()
            return doc_id

    async def list(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT id, name, created_at FROM documents WHERE user_id=? ORDER BY id DESC",
                (user_id,),
            ) as cur:
                return [
                    {"id": r[0], "name": r[1], "created_at": r[2]}
                    for r in await cur.fetchall()
                ]

    async def delete(self, doc_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute("DELETE FROM documents WHERE id=? AND user_id=?", (doc_id, user_id))
            await db.execute("DELETE FROM chunks WHERE doc_id=? AND user_id=?", (doc_id, user_id))
            await db.commit()
            return cur.rowcount == 1

    async def search(self, user_id: int, query: str, limit: int = 5) -> list[dict]:
        tokens = [t.lower() for t in re.findall(r"\w+", query) if len(t) > 2]
        if not tokens:
            return []
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT c.doc_id, d.name, c.page, c.text FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.user_id=?",
                (user_id,),
            ) as cur:
                rows = await cur.fetchall()
        scored = []
        for doc_id, name, page, text in rows:
            lower = text.lower()
            score = sum(lower.count(token) for token in tokens)
            if score:
                scored.append((score, {"doc_id": doc_id, "name": name, "page": page, "snippet": text[:600]}))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]
