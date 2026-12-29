"""Allowlist/admin/support auth as a PTB group=-1 TypeHandler-compatible callable."""
from __future__ import annotations

import inspect
import time

from telegram.ext import ApplicationHandlerStop

from agenttg.config import Settings

# last_seen کاربران حداکثر هر ۶ ساعت یک‌بار به‌روز می‌شود تا آمار فعالیت دقیق بماند
# ولی هر پیام یک نوشتن SQLite نسازد.
_TOUCH_INTERVAL_SECONDS = 6 * 3600


def is_admin(settings: Settings, user_id: int) -> bool:
    return user_id in settings.bot.admin_ids


def is_support(settings: Settings, user_id: int) -> bool:
    return user_id in getattr(settings.bot, "support_ids", [])


def is_staff(settings: Settings, user_id: int) -> bool:
    return is_admin(settings, user_id) or is_support(settings, user_id)


def is_allowed(settings: Settings, user_id: int) -> bool:
    return (
        settings.bot.public
        or user_id in settings.bot.admin_ids
        or is_support(settings, user_id)
        or user_id in settings.bot.allowed_user_ids
    )


class AuthMiddleware:
    """با TypeHandler در گروه -۱ ثبت می‌شود؛ کاربر غیرمجاز یا مسدودشده را متوقف می‌کند."""

    def __init__(self, settings: Settings, block_checker=None, user_touch=None) -> None:
        self._settings = settings
        self._block_checker = block_checker
        self._user_touch = user_touch
        self._last_touch: dict[int, float] = {}
        self._touch_meta: bool | None = None

    def _touch_accepts_meta(self) -> bool:
        if self._touch_meta is not None:
            return self._touch_meta
        try:
            params = inspect.signature(self._user_touch).parameters
            accepts = "username" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
        except (TypeError, ValueError):
            accepts = True
        self._touch_meta = accepts
        return accepts

    async def _touch(self, user_id: int, username: str | None = None, full_name: str | None = None) -> None:
        if self._user_touch is None:
            return
        now = time.monotonic()
        last = self._last_touch.get(user_id)
        if last is not None and now - last < _TOUCH_INTERVAL_SECONDS:
            return
        if len(self._last_touch) > 5000:
            cutoff = now - 2 * 86400
            stale = [uid for uid, ts in self._last_touch.items() if ts < cutoff]
            for uid in stale:
                self._last_touch.pop(uid, None)
        self._last_touch[user_id] = now
        try:
            if self._touch_accepts_meta():
                await self._user_touch(user_id, username=username, full_name=full_name)
            else:
                await self._user_touch(user_id)
        except Exception:
            self._last_touch.pop(user_id, None)

    async def __call__(self, update, context) -> None:
        user = update.effective_user
        if (
            user is not None
            and self._block_checker is not None
            and not is_staff(self._settings, user.id)
        ):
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
                username = getattr(user, "username", None)
                full_name = getattr(user, "full_name", None)
                if not full_name:
                    first = getattr(user, "first_name", "") or ""
                    last = getattr(user, "last_name", "") or ""
                    full_name = " ".join(part for part in (first, last) if part) or None
                await self._touch(user.id, username=username, full_name=full_name)
            return
        is_group = update.effective_chat is not None and update.effective_chat.type != "private"
        if update.message is not None and not is_group:
            await update.message.reply_text("⛔ دسترسی ندارید")
        raise ApplicationHandlerStop
