"""Allowlist/admin auth as a PTB group=-1 TypeHandler-compatible callable."""
from __future__ import annotations

from telegram.ext import ApplicationHandlerStop

from agenttg.config import Settings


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
        self._seen_users: set[int] = set()

    async def _touch(self, user_id: int) -> None:
        if self._user_touch is None or user_id in self._seen_users:
            return
        self._seen_users.add(user_id)
        try:
            await self._user_touch(user_id)
        except Exception:
            self._seen_users.discard(user_id)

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
