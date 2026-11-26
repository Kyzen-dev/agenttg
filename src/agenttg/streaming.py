"""Streaming replies to Telegram: throttled edits, 429 handling, 4096 chunking."""
from __future__ import annotations

import asyncio
import logging
import time

from telegram.error import RetryAfter, TelegramError

logger = logging.getLogger(__name__)

CHUNK_LIMIT = 3900


def _chunk_text(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    chunks = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            chunks.append(text[:limit])
            text = text[limit:]
        else:
            chunks.append(text[:cut])
            text = text[cut:].lstrip("\n")
    return chunks


class ResponseStreamer:
    def __init__(self, bot, chat_id: int, interval_s: float = 2.0, reply_to: int | None = None) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._interval = interval_s
        self._reply_to = reply_to
        self._msg = None
        self._last_edit = 0.0

    async def start(self):
        self._msg = await self._bot.send_message(
            self._chat_id, "⏳ در حال فکر کردن…", reply_to_message_id=self._reply_to
        )
        self._last_edit = time.monotonic()
        return self._msg

    async def _edit(self, text: str, reply_markup=None):
        return await self._bot.edit_message_text(
            text, chat_id=self._chat_id, message_id=self._msg.message_id, reply_markup=reply_markup
        )

    async def update(self, text: str) -> None:
        if self._msg is None:
            return
        now = time.monotonic()
        if now - self._last_edit < self._interval:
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
                for attempt in (1, 2):
                    try:
                        messages.append(await self._edit(chunk, markup))
                        break
                    except RetryAfter as exc:
                        if attempt == 2:
                            raise
                        await asyncio.sleep(exc.retry_after)
            else:
                messages.append(await self._bot.send_message(self._chat_id, chunk, reply_markup=markup))
        return messages

    async def cancel(self) -> None:
        if self._msg is not None:
            try:
                await self._edit("⛔ لغو شد")
            except TelegramError as exc:
                logger.debug("cancel edit failed: %s", exc)
