"""Allowlist/admin auth as a PTB group=-1 TypeHandler-compatible callable."""
from __future__ import annotations

import time

from telegram.ext import ApplicationHandlerStop

from agenttg.config import Settings

# last_seen کاربران حداکثر هر ۶ ساعت یک‌بار به‌روز می‌شود تا آمار فعالیت دقیق بماند
# ولی هر پیام یک نوشتن SQLite نسازد.
_TOUCH_INTERVAL_SECONDS = 6 * 3600


def is_allowed(settings: Settings, user_id: int) -> bool:
    return (
        settings.bot.public
        or user_id in settings.bot.admin_ids
        or user_id in settings.bot.allowed_user_ids
    )


def is_admin(settings: Settings, user_id: int) -> bool:
    return user_id in settings.bot.admin_ids


class AuthMiddleware:
    """با TypeHandler در گروه -۱ ثبت می‌شود؛ کاربر غیرمجاز یا مسدودشده را متوقف می‌کند."""

    def __init__(self, settings: Settings, block_checker=None, user_touch=None) -> None:
        self._settings = settings
        self._block_checker = block_checker
        self._user_touch = user_touch
        self._last_touch: dict[int, float] = {}

    async def _touch(self, user_id: int) -> None:
        if self._user_touch is None:
            return
        now = time.monotonic()
        last = self._last_touch.get(user_id)
        if last is not None and now - last < _TOUCH_INTERVAL_SECONDS:
            return
        self._last_touch[user_id] = now
        try:
            await self._user_touch(user_id)
        except Exception:
            self._last_touch.pop(user_id, None)

    async def __call__(self, update, context) -> None:
        user = update.effective_user
        if user is not None and self._block_checker is not None and not is_admin(self._settings, user.id):
            try:
                blocked = await self._block_checker(user.id)
            except Exception:
                blocked = False
            if blocked:
                is_group = (
                    update.effective_chat is not None and update.effective_chat.type != "private"
                )
                if update.message is not None and not is_group:
                    await update.message.reply_text("⛔ دسترسی شما به این ربات مسدود شده است.")
                raise ApplicationHandlerStop
        if user is not None and is_allowed(self._settings, user.id):
            chat = update.effective_chat
            if chat is None or chat.type == "private":
                await self._touch(user.id)
            return
        is_group = update.effective_chat is not None and update.effective_chat.type != "private"
        if update.message is not None and not is_group:
            await update.message.reply_text("⛔ دسترسی ندارید")
        raise ApplicationHandlerStop
