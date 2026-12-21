"""Daily 09:00 Tehran briefing: today's reminders + latest AI news with sources."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import jdatetime
from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.keyboards import back_row
from agenttg.tools.web_search import web_search_tool

logger = logging.getLogger(__name__)


def _today_jalali() -> str:
    j = jdatetime.datetime.now()
    weekdays = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]
    return f"{weekdays[j.weekday()]} {j.day} {j.j_months_fa[j.month - 1]} {j.year}"


async def build_briefing(deps: Deps, user_id: int) -> str:
    rows = [r for r in await deps.reminders.list_for_user(user_id) if r.enabled]
    today = jdatetime.datetime.now().date()
    todays = []
    for r in rows:
        rj = jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(r.next_run_at_utc)).date()
        if rj == today:
            todays.append(r)
    lines = [f"🌅 Briefing امروز — {_today_jalali()}", ""]
    if todays:
        lines.append("⏰ کارهای امروز:")
        lines.extend(f"• {r.text}" for r in todays)
    else:
        lines.append("یادآور امروز نداری.")
    try:
        news = await web_search_tool(deps.settings.tools).ainvoke({"query": "آخرین اخبار هوش مصنوعی امروز", "max_results": 3})
        lines += ["", "🤖 تازه‌ترین اخبار AI:", news[:1800]]
    except Exception as exc:
        logger.warning("briefing news search failed: %s", exc)
        lines += ["", "اخبار امروز در دسترس نیست."]
    return "\n".join(lines)


async def send_briefing(deps: Deps, user_id: int, bot) -> bool:
    try:
        text = await build_briefing(deps, user_id)
        await bot.send_message(user_id, text, reply_markup=InlineKeyboardMarkup([back_row()]))
        return True
    except Exception as exc:
        logger.warning("briefing send failed for %s: %s", user_id, exc)
        return False


def _seconds_until_next_9am() -> float:
    now = datetime.now(ZoneInfo("Asia/Tehran"))
    target = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return max(1.0, (target - now).total_seconds())


async def is_briefing_enabled(deps: Deps, user_id: int) -> bool:
    state_val = deps.user_state.get(user_id, {}).get("briefing_enabled")
    if state_val is not None:
        return state_val != "off" and state_val is not False
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(user_id)
        if stored.get("briefing_enabled") == "off":
            return False
    return True


async def daily_briefing_loop(deps: Deps, bot) -> None:
    while True:
        await asyncio.sleep(_seconds_until_next_9am())
        for user_id in set(deps.settings.bot.admin_ids + deps.settings.bot.allowed_user_ids):
            if await is_briefing_enabled(deps, user_id):
                await send_briefing(deps, user_id, bot)
