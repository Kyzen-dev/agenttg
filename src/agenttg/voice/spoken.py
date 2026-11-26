"""Prepare assistant text for Persian speech synthesis (short, clean, speakable)."""
from __future__ import annotations

import re

_MD = re.compile(r"(\*\*|__|`|#{1,6}\s?|>\s?)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+")
_LATIN = re.compile(r"[A-Za-z]+")
_EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿️]", flags=re.UNICODE)


def prepare_spoken_text(text: str, max_chars: int = 600) -> str:
    text = _LINK.sub(r"\1", text)
    text = _URL.sub(" ", text)
    text = _MD.sub("", text)
    text = _EMOJI.sub(" ", text)
    text = _LATIN.sub(" ", text)  # نرمال‌ساز Cilla لاتین را حذف می‌کند؛ بهتر است خودمان تمیز کنیم
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    sentence_end = max(cut.rfind("."), cut.rfind("؟"), cut.rfind("!"))
    if sentence_end > max_chars // 2:
        return cut[: sentence_end + 1]
    return cut.rstrip() + "…"
