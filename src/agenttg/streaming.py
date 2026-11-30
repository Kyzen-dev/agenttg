"""Streaming replies to Telegram: throttled edits, 429 handling, 4096 chunking."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from html import escape

from telegram.error import RetryAfter, TelegramError

logger = logging.getLogger(__name__)

CHUNK_LIMIT = 3900

_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_MD_CODE = re.compile(r"`([^`\n]+)`")


def format_html(text: str) -> str:
    """قالب‌بندی امن پاسخ مدل برای parse_mode=HTML؛ متن کاربر/وب escape می‌شود."""
    escaped = escape(text, quote=False)
    escaped = _MD_CODE.sub(r"<code>\1</code>", escaped)
    escaped = _MD_BOLD.sub(r"<b>\1</b>", escaped)
    escaped = _MD_ITALIC.sub(r"<i>\1</i>", escaped)
    return _MD_LINK.sub(r'<a href="\2">\1</a>', escaped)


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _chunk_text(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    """شکستن متن بر اساس طول UTF-16 (معیار واقعی تلگرام، نه code point)."""
    chunks = []
    start = 0
    units = 0
    last_nl = -1
    i = 0
    while i < len(text):
        ch = text[i]
        u = 2 if ord(ch) > 0xFFFF else 1
        if units + u > limit:
            cut = last_nl if last_nl > start else i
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
    return chunks


async def _retrying(coro_factory):
    for attempt in (1, 2):
        try:
            return await coro_factory()
        except RetryAfter as exc:
            if attempt == 2:
                raise
            await asyncio.sleep(exc.retry_after)


class ResponseStreamer:
    def __init__(self, bot, chat_id: int, interval_s: float = 2.0, reply_to: int | None = None) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._interval = interval_s
        self._reply_to = reply_to
        self._msg = None
        self._last_edit = 0.0

    async def start(self, reply_markup=None):
        self._msg = await self._bot.send_message(
            self._chat_id, "⏳ در حال فکر کردن…", reply_to_message_id=self._reply_to, reply_markup=reply_markup
        )
        self._last_edit = time.monotonic()
        return self._msg

    async def _edit(self, text: str, reply_markup=None):
        return await self._bot.edit_message_text(
            format_html(text), chat_id=self._chat_id, message_id=self._msg.message_id,
            reply_markup=reply_markup, parse_mode="HTML",
        )

    async def update(self, text: str, force: bool = False) -> None:
        if self._msg is None:
            return
        now = time.monotonic()
        if not force and now - self._last_edit < self._interval:
            return
        try:
            await self._edit(text)
            self._last_edit = now
        except TelegramError as exc:
            logger.debug("stream update skipped: %s", exc)

    async def finish(self, text: str, reply_markup=None) -> list:
        chunks = _chunk_text(text)
        messages = []
        for i, chunk in enumerate(chunks):
            is_last = i == len(chunks) - 1
            markup = reply_markup if is_last else None
            if i == 0 and self._msg is not None:
                messages.append(await _retrying(lambda c=chunk, m=markup: self._edit(c, m)))
            else:
                messages.append(
                    await _retrying(
                        lambda c=chunk, m=markup: self._bot.send_message(
                            self._chat_id, format_html(c), reply_markup=m, parse_mode="HTML"
                        )
                    )
                )
        return messages

    async def cancel(self) -> None:
        if self._msg is not None:
            try:
                await self._edit("⛔ لغو شد")
            except TelegramError as exc:
                logger.debug("cancel edit failed: %s", exc)
