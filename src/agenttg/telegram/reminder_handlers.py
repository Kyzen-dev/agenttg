"""Reminder list/cancel handlers for the Telegram bot."""
from __future__ import annotations

from datetime import datetime

import jdatetime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps

_REC_FA = {"once": "یک‌بار", "daily": "روزانه", "weekly": "هفتگی"}


def _fa_dt(ts: float) -> str:
    j = jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(ts))
    return f"{j.year}/{j.month:02d}/{j.day:02d} {j.hour:02d}:{j.minute:02d}"


async def on_reminders(deps: Deps, user_id: int, bot) -> tuple[str, InlineKeyboardMarkup]:
    rows = [r for r in await deps.reminders.list_for_user(user_id) if r.enabled]
    if not rows:
        return "یادآور فعالی نداری. بگو چی و کی یادت بدم.", InlineKeyboardMarkup(
            [[InlineKeyboardButton("◀ بازگشت", callback_data="nav:start")]]
        )
    lines = []
    buttons = []
    for r in rows:
        lines.append(f"#{r.id} · {r.text}\n🕒 {_fa_dt(r.next_run_at_utc)} · {_REC_FA[r.recurrence]}")
        buttons.append([InlineKeyboardButton(f"🗑 حذف #{r.id}", callback_data=f"cancel_reminder:{r.id}")])
    buttons.append([InlineKeyboardButton("◀ بازگشت", callback_data="nav:start")])
    return "⏰ یادآورهای تو:\n\n" + "\n\n".join(lines), InlineKeyboardMarkup(buttons)


async def on_cancel_reminder(deps: Deps, reminder_id: int, user_id: int) -> bool:
    return await deps.reminders.cancel(reminder_id, user_id)
