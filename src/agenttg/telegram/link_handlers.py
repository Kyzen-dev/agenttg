"""خلاصهٔ لینک وب‌سایت با یک پیام: تشخیص لینک در چت خصوصی + کارت دعوت دکمه‌دار."""
from __future__ import annotations

import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram import handlers as h

_URL_RE = re.compile(r"https?://[^\s]+")
_TRAILING_PUNCT = ".,;:!?»)\"'"


def _back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")]])


def extract_http_link(text: str) -> str | None:
    """اولین لینک وب در متن را برگردان (یوتیوب مسیر خودش را دارد و رد می‌شود)."""
    match = _URL_RE.search(text or "")
    if not match:
        return None
    url = match.group(0).rstrip(_TRAILING_PUNCT)
    if not url or "youtube.com" in url or "youtu.be" in url:
        return None
    return url


async def on_link_detected(deps: Deps, bot, chat_id: int, user_id: int, url: str) -> None:
    deps.user_state.setdefault(user_id, {})["pending_link"] = url
    await bot.send_message(
        chat_id,
        f"🔗 لینک پیدا شد:\n{url}\n\nخلاصه‌اش کنم؟",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📖 خلاصه کن", callback_data="link:go")],
                [InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")],
            ]
        ),
    )


async def handle_link_summarize(deps: Deps, bot, chat_id: int, user_id: int) -> None:
    state = deps.user_state.setdefault(user_id, {})
    url = state.pop("pending_link", None)
    if not url:
        await bot.send_message(
            chat_id, "⏳ لینک در حافظه نیست؛ لینک را دوباره بفرست.", reply_markup=_back_markup()
        )
        return
    await h.on_text(
        deps,
        chat_id,
        user_id,
        "این لینک را با ابزار fetch_url بخوان و خلاصهٔ فارسی ساخت‌یافته با نکات کلیدی "
        f"بده و در پایان یک جمع‌بندی یک‌خطی بنویس: {url}",
        bot,
    )
