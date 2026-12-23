"""User-facing progress card for slow operations (image, edit, voice)."""
from __future__ import annotations

import asyncio
import logging
import time
from uuid import uuid4

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.keyboards import back_row

logger = logging.getLogger(__name__)


class ProgressCard:
    """One message edited in place: stage + elapsed + chat action, no spam."""

    def __init__(self, deps: Deps, user_id: int, chat_id: int, bot, title: str, action: str, interval: float = 2.0) -> None:
        self.deps = deps
        self.user_id = user_id
        self.chat_id = chat_id
        self.bot = bot
        self.title = title
        self.action = action
        self.interval = interval
        self.job_id = uuid4().hex[:12]
        self.stage_name = "شروع"
        self.steps = 1
        self._msg = None
        self._last_edit = time.monotonic()
        self._start = time.monotonic()
        self._dirty = True
        self._last_text: str | None = None
        self._action_task: asyncio.Task | None = None
        self._ticker_task: asyncio.Task | None = None
        self._closed = False

    @classmethod
    async def start(cls, deps: Deps, user_id: int, chat_id: int, bot, title: str, action: str) -> ProgressCard:
        card = cls(deps, user_id, chat_id, bot, title, action)
        deps.user_state.setdefault(user_id, {}).setdefault("jobs", {})[card.job_id] = {"cancelled": False}
        card._msg = await bot.send_message(chat_id, card._text(), reply_markup=card._keyboard())
        card._action_task = asyncio.create_task(card._keep_action())
        card._ticker_task = asyncio.create_task(card._auto_tick())
        return card

    def _text(self) -> str:
        elapsed = int(time.monotonic() - self._start)
        bar = "█" * min(self.steps, 8) + "░" * max(8 - self.steps, 0)
        return (
            f"{self.title}\n\n"
            f"وضعیت: {self.stage_name}\n"
            f"پیشرفت: {bar} ({self.steps}/8)\n"
            f"زمان سپریشده: {elapsed} ثانیه"
        )

    def _keyboard(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup([[InlineKeyboardButton("⛔ لغو", callback_data=f"job:cancel:{self.job_id}")]])

    async def _auto_tick(self) -> None:
        while not self._closed:
            await asyncio.sleep(self.interval)
            await self.tick()

    async def _keep_action(self) -> None:
        while True:
            await asyncio.sleep(4)
            try:
                await self.bot.send_chat_action(self.chat_id, self.action)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("chat action failed: %s", exc)

    async def _edit(self, keyboard=None) -> None:
        if self._msg is None or self._closed:
            return
        text = self._text()
        if text == self._last_text and keyboard is None:
            return
        try:
            await self.bot.edit_message_text(
                text,
                chat_id=self.chat_id,
                message_id=self._msg.message_id,
                reply_markup=keyboard,
            )
            self._last_edit = time.monotonic()
            self._last_text = text
            self._dirty = False
        except Exception as exc:
            logger.debug("progress edit failed: %s", exc)

    async def stage(self, name: str, step: int | None = None) -> None:
        self.stage_name = name
        if step is not None:
            self.steps = max(1, min(step, 8))
        self._dirty = True

    async def tick(self) -> None:
        if self._closed:
            return
        if time.monotonic() - self._last_edit < self.interval:
            return
        # حتی وقتی مرحله عوض نشده، زمان سپری‌شده و نوار پیشرفت باید زنده بماند
        await self._edit(self._keyboard())

    def cancelled(self) -> bool:
        return bool(self.deps.user_state.get(self.user_id, {}).get("jobs", {}).get(self.job_id, {}).get("cancelled"))

    @property
    def closed(self) -> bool:
        return self._closed

    async def finish(self, text: str, reply_markup=None) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_action()
        if self._msg is None:
            return
        if reply_markup is None:
            reply_markup = InlineKeyboardMarkup([back_row()])
        elapsed = int(time.monotonic() - self._start)
        try:
            await self.bot.edit_message_text(
                f"{text}\n⏱ {elapsed} ثانیه",
                chat_id=self.chat_id,
                message_id=self._msg.message_id,
                reply_markup=reply_markup,
            )
        except Exception as exc:
            logger.debug("progress finish failed: %s", exc)
        self.deps.user_state.get(self.user_id, {}).get("jobs", {}).pop(self.job_id, None)

    async def done(self, text: str = "کار", reply_markup=None) -> None:
        await self.finish(f"✅ {text} — انجام شد", reply_markup)

    async def failed(self, text: str) -> None:
        await self.finish(f"⚠️ {text}")

    def _stop_action(self) -> None:
        for task in (self._action_task, self._ticker_task):
            if task is not None:
                task.cancel()
        self._action_task = None
        self._ticker_task = None
