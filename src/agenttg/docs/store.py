"""SQLite-backed document chunks scoped by user with Persian normalization + FTS5/BM25."""
from __future__ import annotations

import re
import time
from pathlib import Path

import aiosqlite


def documents_db_path(settings) -> Path:
    return Path(settings.db.sqlite_path).parent / "documents.db"


_PERSIAN_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ئ": "ی",
        "ك": "ک",
        "ة": "ه",
        "ۀ": "ه",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ؤ": "و",
        "٠": "0",
        "١": "1",
        "٢": "2",
        "٣": "3",
        "٤": "4",
        "٥": "5",
        "٦": "6",
        "٧": "7",
        "٨": "8",
        "٩": "9",
        "۰": "0",
        "۱": "1",
        "۲": "2",
        "۳": "3",
        "۴": "4",
        "۵": "5",
        "۶": "6",
        "۷": "7",
        "۸": "8",
        "۹": "9",
        "\u200c": " ",
        "\u200f": "",
        "\u200e": "",
    }
)
_DIACRITICS_RE = re.compile(r"[\u064b-\u065f\u0670\u0640]")


def normalize_persian(text: str) -> str:
    """نرمال‌سازی حروف فارسی/عربی، اعداد و نیم‌فاصله برای جستجوی دقیق‌تر."""
    cleaned = _DIACRITICS_RE.sub("", (text or "").translate(_PERSIAN_MAP)).lower()
    return re.sub(r"\s+", " ", cleaned).strip()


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

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    doc_id UNINDEXED,
    user_id UNINDEXED,
    norm_text
);
"""


class DocumentStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)
        self._fts_ready = False

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            try:
                await db.executescript(_FTS_SCHEMA)
                self._fts_ready = True
                # همگام‌سازی اولیه برای اسناد قدیمی که پیش از FTS5 ذخیره شده‌اند
                async with db.execute(
                    "SELECT c.id, c.doc_id, c.user_id, c.text FROM chunks c "
                    "WHERE NOT EXISTS (SELECT 1 FROM chunks_fts f WHERE f.chunk_id = c.id)"
                ) as cur:
                    missing = await cur.fetchall()
                for cid, did, uid, text in missing:
                    await db.execute(
                        "INSERT INTO chunks_fts (chunk_id, doc_id, user_id, norm_text) VALUES (?,?,?,?)",
                        (cid, did, uid, normalize_persian(text)),
                    )
            except Exception:
                self._fts_ready = False
            await db.commit()

    async def add(self, user_id: int, name: str, pages: list[tuple[int, str]]) -> int:
        from agenttg.docs.extract import split_chunks

        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute(
                "INSERT INTO documents (user_id, name, created_at) VALUES (?,?,?)",
                (user_id, name, time.time()),
            )
            doc_id = cur.lastrowid
            for page, text in pages:
                for chunk in split_chunks(text):
                    c_cur = await db.execute(
                        "INSERT INTO chunks (doc_id, user_id, page, text) VALUES (?,?,?,?)",
                        (doc_id, user_id, page, chunk),
                    )
                    if self._fts_ready:
                        await db.execute(
                            "INSERT INTO chunks_fts (chunk_id, doc_id, user_id, norm_text) VALUES (?,?,?,?)",
                            (c_cur.lastrowid, doc_id, user_id, normalize_persian(chunk)),
                        )
            await db.commit()
            return doc_id

    async def list(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT d.id, d.name, d.created_at, COUNT(c.id) "
                "FROM documents d LEFT JOIN chunks c ON c.doc_id = d.id AND c.user_id = d.user_id "
                "WHERE d.user_id=? GROUP BY d.id ORDER BY d.id DESC",
                (user_id,),
            ) as cur:
                return [
                    {"id": r[0], "name": r[1], "created_at": r[2], "chunks": r[3]}
                    for r in await cur.fetchall()
                ]

    async def get_text(self, doc_id: int, user_id: int, max_chars: int = 8000) -> tuple[str, str] | None:
        """برگرداندن (نام سند، متن یکپارچه) فقط برای صاحب سند."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT name FROM documents WHERE id=? AND user_id=?",
                (doc_id, user_id),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return None
            name = row[0]
            async with db.execute(
                "SELECT page, text FROM chunks WHERE doc_id=? AND user_id=? ORDER BY page, id",
                (doc_id, user_id),
            ) as cur:
                chunks = await cur.fetchall()
        parts: list[str] = []
        total = 0
        for page, text in chunks:
            block = f"[صفحه {page}] {text}"
            if total + len(block) > max_chars:
                remaining = max_chars - total
                if remaining > 50:
                    parts.append(block[:remaining])
                break
            parts.append(block)
            total += len(block) + 2
        return name, "\n\n".join(parts)

    async def delete(self, doc_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM documents WHERE id=? AND user_id=?", (doc_id, user_id))
            await db.execute("DELETE FROM chunks WHERE doc_id=? AND user_id=?", (doc_id, user_id))
            if self._fts_ready:
                try:
                    await db.execute("DELETE FROM chunks_fts WHERE doc_id=? AND user_id=?", (doc_id, user_id))
                except Exception:
                    pass
            await db.commit()
            return cur.rowcount == 1

    async def delete_all(self, user_id: int) -> int:
        """حذف همهٔ اسناد و قطعه‌های کاربر؛ تعداد اسناد حذف‌شده را برمی‌گرداند."""
        async with aiosqlite.connect(self._db, timeout=10) as db:
            cur = await db.execute("DELETE FROM documents WHERE user_id=?", (user_id,))
            await db.execute("DELETE FROM chunks WHERE user_id=?", (user_id,))
            if self._fts_ready:
                try:
                    await db.execute("DELETE FROM chunks_fts WHERE user_id=?", (user_id,))
                except Exception:
                    pass
            await db.commit()
            return int(cur.rowcount or 0)

    async def search(self, user_id: int, query: str, limit: int = 5) -> list[dict]:
        norm_query = normalize_persian(query)
        tokens = [t for t in re.findall(r"\w+", norm_query) if len(t) >= 2]
        if not tokens:
            return []
        if self._fts_ready:
            fts_query = " OR ".join(f'"{t}"*' for t in tokens[:12])
            try:
                async with aiosqlite.connect(self._db, timeout=10) as db:
                    async with db.execute(
                        "SELECT c.doc_id, d.name, c.page, c.text, bm25(chunks_fts) AS rank "
                        "FROM chunks_fts "
                        "JOIN chunks c ON c.id = chunks_fts.chunk_id "
                        "JOIN documents d ON d.id = c.doc_id "
                        "WHERE chunks_fts.user_id = ? AND chunks_fts MATCH ? "
                        "ORDER BY rank LIMIT ?",
                        (user_id, fts_query, limit),
                    ) as cur:
                        rows = await cur.fetchall()
                if rows:
                    return [
                        {"doc_id": doc_id, "name": name, "page": page, "snippet": text[:600]}
                        for doc_id, name, page, text, _ in rows
                    ]
            except Exception:
                pass
        async with aiosqlite.connect(self._db, timeout=10) as db:
            async with db.execute(
                "SELECT c.doc_id, d.name, c.page, c.text FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.user_id=?",
                (user_id,),
            ) as cur:
                rows = await cur.fetchall()
        scored = []
        for doc_id, name, page, text in rows:
            norm_text = normalize_persian(text)
            score = sum(norm_text.count(token) for token in tokens)
            if score:
                scored.append((score, {"doc_id": doc_id, "name": name, "page": page, "snippet": text[:600]}))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]
