"""Message formatting helpers for telegram-actions (UTF-16 aware chunking)."""
from __future__ import annotations

MAX_MESSAGE_UNITS = 4096


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def split_message(text: str, limit: int = MAX_MESSAGE_UNITS) -> list[str]:
    """Split text into Telegram-safe chunks measured in UTF-16 code units.

    Prefers newline boundaries and never splits inside a surrogate pair.
    """
    if text == "":
        return [""]
    chunks: list[str] = []
    start = 0
    i = 0
    units = 0
    last_nl = -1
    while i < len(text):
        ch = text[i]
        u = 2 if ord(ch) > 0xFFFF else 1
        if units + u > limit:
            cut = last_nl if last_nl > start else i
            if cut <= start:
                cut = i
            chunks.append(text[start:cut])
            start = cut
            while start < len(text) and text[start] == "\n":
                start += 1
            i = start
            units = 0
            last_nl = -1
            continue
        units += u
        if ch == "\n":
            last_nl = i
        i += 1
    if start < len(text):
        chunks.append(text[start:])
    return chunks or [text]
