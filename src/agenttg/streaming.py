"""Streaming replies to Telegram: throttled edits, 429 handling, 4096 chunking."""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from html import escape

from telegram.error import BadRequest, RetryAfter, TelegramError

logger = logging.getLogger(__name__)

CHUNK_LIMIT = 3900

_MD_FENCE = re.compile(r"```(?:[A-Za-z0-9_+-]+)?\n?([\s\S]*?)```")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_MD_CODE = re.compile(r"`([^`\n]+)`")
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


def _format_blockquotes(text: str) -> str:
    """تبدیل خطوط متوالی نقل‌قول (&gt; ...) به تگ <blockquote> تلگرام."""
    lines = text.split("\n")
    out: list[str] = []
    quote_buf: list[str] = []

    def flush() -> None:
        if quote_buf:
            out.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
            quote_buf.clear()

    for line in lines:
        if line.startswith("&gt; "):
            quote_buf.append(line[5:])
        elif line == "&gt;":
            quote_buf.append("")
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


def format_html(text: str) -> str:
    """قالب‌بندی امن پاسخ مدل برای parse_mode=HTML؛ کد، تیتر، نقل‌قول و لینک‌ها امن تبدیل می‌شوند."""
    if not text:
        return ""
    placeholders: dict[str, str] = {}

    def _stash(html_snippet: str) -> str:
        token = f"\x00PH{len(placeholders)}\x00"
        placeholders[token] = html_snippet
        return token

    escaped = escape(text, quote=True)
    # 1) بلوک‌های کد چندخطی پیش از قوانین inline محافظت شوند
    escaped = _MD_FENCE.sub(
        lambda m: _stash(f"<pre><code>{m.group(1).strip(chr(10))}</code></pre>"),
        escaped,
    )
    # 2) کدهای inline نیز از bold/italic محافظت شوند
    escaped = _MD_CODE.sub(lambda m: _stash(f"<code>{m.group(1)}</code>"), escaped)
    # ۴) فهرست‌های خطی مدل به بولت خوانا تبدیل شوند (داخل کدها قبلاً ذخیره شده‌اند)
    escaped = re.sub(r"(?m)^[ \t]*- (?=\S)", "• ", escaped)
    # 3) تیترهای Markdown به بولد تبدیل شوند
    escaped = _MD_HEADING.sub(lambda m: f"<b>{m.group(2).strip()}</b>", escaped)
    # 4) نقل‌قول‌ها
    escaped = _format_blockquotes(escaped)
    # 5) فرمت‌های inline
    escaped = _MD_BOLD.sub(r"<b>\1</b>", escaped)
    escaped = _MD_ITALIC.sub(r"<i>\1</i>", escaped)
    escaped = _MD_LINK.sub(r'<a href="\2">\1</a>', escaped)
    for token, html_snippet in placeholders.items():
        escaped = escaped.replace(token, html_snippet)
    return escaped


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
            delay = exc.retry_after
            delay = delay.total_seconds() if hasattr(delay, "total_seconds") else float(delay)
            await asyncio.sleep(delay)


class ResponseStreamer:
    def __init__(
        self,
        bot,
        chat_id: int,
        interval_s: float = 2.0,
        reply_to: int | None = None,
        use_draft: bool = False,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._interval = interval_s
        self._reply_to = reply_to
        self._msg = None
        self._last_edit = 0.0
        self._use_draft = bool(use_draft)
        self._draft_active = False
        self._draft_id = secrets.randbelow(2_000_000_000) + 1
        self._start_markup = None

    async def _draft(self, text: str) -> bool:
        fn = getattr(self._bot, "send_message_draft", None)
        if fn is None:
            return False
        try:
            result = await fn(
                self._chat_id, draft_id=self._draft_id, text=format_html(text), parse_mode="HTML"
            )
            return result is not False
        except BadRequest as exc:
            message = str(exc)
            if "parse" in message.lower() or "entit" in message.lower():
                try:
                    result = await fn(
                        self._chat_id, draft_id=self._draft_id, text=text, parse_mode=None
                    )
                    return result is not False
                except TelegramError:
                    return False
            logger.debug("draft update failed: %s", exc)
            return False
        except TelegramError as exc:
            logger.debug("draft update failed: %s", exc)
            return False

    async def start(self, reply_markup=None):
        self._start_markup = reply_markup
        if self._use_draft:
            if await self._draft("⏳ در حال فکر کردن… (توقف: /stop)"):
                self._draft_active = True
                self._last_edit = time.monotonic()
                return None
            self._use_draft = False
        self._msg = await self._bot.send_message(
            self._chat_id, "⏳ در حال فکر کردن…", reply_to_message_id=self._reply_to, reply_markup=reply_markup
        )
        self._last_edit = time.monotonic()
        return self._msg

    async def _edit(self, text: str, reply_markup=None):
        try:
            return await self._bot.edit_message_text(
                format_html(text), chat_id=self._chat_id, message_id=self._msg.message_id,
                reply_markup=reply_markup, parse_mode="HTML",
            )
        except BadRequest as exc:
            message = str(exc)
            if "Message is not modified" in message:
                return self._msg
            if "parse" in message.lower() or "entit" in message.lower():
                # Malformed nested markdown: retry as plain text, never lose the answer.
                return await self._bot.edit_message_text(
                    text, chat_id=self._chat_id, message_id=self._msg.message_id,
                    reply_markup=reply_markup, parse_mode=None,
                )
            raise

    async def _send_formatted(self, text: str, **kwargs):
        """Send an HTML-formatted chunk; fall back to plain text if Telegram rejects entities."""
        try:
            return await self._bot.send_message(
                self._chat_id, format_html(text), parse_mode="HTML", **kwargs
            )
        except BadRequest as exc:
            message = str(exc)
            if "parse" in message.lower() or "entit" in message.lower():
                return await self._bot.send_message(
                    self._chat_id, text, parse_mode=None, **kwargs
                )
            raise

    async def update(self, text: str, force: bool = False) -> None:
        if not self._draft_active and self._msg is None:
            return
        now = time.monotonic()
        if not force and now - self._last_edit < self._interval:
            return
        if self._draft_active:
            if await self._draft(text):
                self._last_edit = now
                return
            self._draft_active = False
            try:
                self._msg = await self._bot.send_message(
                    self._chat_id,
                    format_html(text),
                    reply_to_message_id=self._reply_to,
                    reply_markup=self._start_markup,
                    parse_mode="HTML",
                )
                self._last_edit = now
            except TelegramError as exc:
                logger.debug("draft fallback send failed: %s", exc)
            return
        try:
            await self._edit(text)
            self._last_edit = now
        except TelegramError as exc:
            logger.debug("stream update skipped: %s", exc)

    async def finish(self, text: str, reply_markup=None) -> list:
        if not (text or "").strip():
            text = "پاسخی ساخته نشد؛ لطفاً دوباره تلاش کن."
        chunks = _chunk_text(text)
        messages = []
        if self._draft_active:
            self._draft_active = False
            for i, chunk in enumerate(chunks):
                is_last = i == len(chunks) - 1
                markup = reply_markup if is_last else None
                extra = {"reply_to_message_id": self._reply_to} if i == 0 and self._reply_to else {}
                messages.append(
                    await _retrying(
                        lambda c=chunk, m=markup, e=extra: self._send_formatted(
                            c, reply_markup=m, **e
                        )
                    )
                )
            return messages
        for i, chunk in enumerate(chunks):
            is_last = i == len(chunks) - 1
            markup = reply_markup if is_last else None
            if i == 0 and self._msg is not None:
                messages.append(await _retrying(lambda c=chunk, m=markup: self._edit(c, m)))
            else:
                messages.append(
                    await _retrying(
                        lambda c=chunk, m=markup: self._send_formatted(c, reply_markup=m)
                    )
                )
        return messages

    async def cancel(self, reply_markup=None) -> None:
        if self._draft_active:
            self._draft_active = False
            try:
                await self._bot.send_message(
                    self._chat_id, "⛔ لغو شد", parse_mode="HTML", reply_markup=reply_markup
                )
            except TelegramError as exc:
                logger.debug("cancel send failed: %s", exc)
            return
        if self._msg is not None:
            try:
                await self._edit("⛔ لغو شد", reply_markup)
            except TelegramError as exc:
                logger.debug("cancel edit failed: %s", exc)
