"""Extract text from user documents (TXT/PDF/DOCX) with hard limits."""
from __future__ import annotations

import re
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 200


class DocumentError(Exception):
    """سند نامعتبر، خیلی بزرگ یا خراب است."""


def _clean(text: str) -> str:
    text = text.replace("\x00", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def extract_text(path: Path) -> list[tuple[int, str]]:
    path = Path(path)
    if not path.exists() or path.stat().st_size > MAX_BYTES:
        raise DocumentError("فایل وجود ندارد یا بزرگتر از ۱۰ مگابایت است")
    suffix = path.suffix.lower()
    try:
        if suffix == ".txt":
            return [(1, _clean(path.read_text(encoding="utf-8", errors="replace")))]
        if suffix == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            if len(reader.pages) > MAX_PAGES:
                raise DocumentError("سند بیشتر از ۲۰۰ صفحه است")
            return [
                (i + 1, _clean(page.extract_text() or ""))
                for i, page in enumerate(reader.pages)
                if _clean(page.extract_text() or "")
            ]
        if suffix == ".docx":
            from docx import Document

            doc = Document(str(path))
            if len(doc.paragraphs) > MAX_PAGES * 20:
                raise DocumentError("سند خیلی طولانی است")
            text = _clean("\n".join(p.text for p in doc.paragraphs))
            return [(1, text)] if text else []
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(f"خواندن سند ناموفق بود: {type(exc).__name__}") from exc
    raise DocumentError("فرمت پشتیبانی نشده (TXT، PDF یا DOCX بفرست)")


def split_chunks(text: str, size: int = 800) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for word in words:
        if length + len(word) + 1 > size and current:
            chunks.append(" ".join(current))
            current, length = [], 0
        current.append(word)
        length += len(word) + 1
    if current:
        chunks.append(" ".join(current))
    return chunks
