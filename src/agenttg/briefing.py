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
from agenttg.tools.web_search import _UNAVAILABLE, web_search_tool

logger = logging.getLogger(__name__)

# تعطیلات رسمی ۱۴۰۵ (کلید: (ماه، روز) شمسی ← عنوان)؛ منبع: تقویم رسمی کشور
HOLIDAYS_1405: dict[tuple[int, int], str] = {
    (1, 1): "نوروز و عید سعید فطر",
    (1, 2): "عید نوروز",
    (1, 3): "عید نوروز",
    (1, 4): "عید نوروز",
    (1, 12): "روز جمهوری اسلامی",
    (1, 13): "روز طبیعت (سیزده‌بدر)",
    (1, 24): "شهادت امام جعفر صادق (ع)",
    (3, 3): "شهادت امام محمد باقر (ع)",
    (3, 6): "عید سعید قربان",
    (3, 14): "رحلت امام خمینی (ره) و عید غدیر",
    (3, 15): "قیام ۱۵ خرداد",
    (4, 3): "تاسوعای حسینی",
    (4, 4): "عاشورای حسینی",
    (5, 13): "اربعین حسینی",
    (5, 21): "رحلت حضرت پیامبر (ص) و شهادت امام حسن مجتبی (ع)",
    (5, 22): "شهادت امام رضا (ع)",
    (5, 30): "شهادت امام حسن عسکری (ع)",
    (6, 8): "میلاد حضرت پیامبر (ص) و امام جعفر صادق (ع)",
    (8, 22): "شهادت حضرت فاطمهٔ زهرا (س)",
    (10, 2): "ولادت امام علی (ع) ـ روز پدر",
    (10, 16): "مبعث حضرت پیامبر (ص)",
    (11, 4): "نیمهٔ شعبان ـ ولادت امام زمان (عج)",
    (11, 22): "پیروزی انقلاب اسلامی",
    (12, 9): "شهادت امیرالمؤمنین علی (ع)",
    (12, 19): "عید سعید فطر",
    (12, 20): "تعطیل عید سعید فطر",
    (12, 29): "روز ملی شدن صنعت نفت",
}


def holiday_title(day) -> str | None:
    """عنوان تعطیل رسمی یک تاریخ شمسی (فعلاً دادهٔ ۱۴۰۵)؛ وگرنه None."""
    if getattr(day, "year", None) != 1405:
        return None
    return HOLIDAYS_1405.get((day.month, day.day))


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
    today_j = jdatetime.date.today()
    today_holiday = holiday_title(today_j)
    if today_holiday:
        lines.append(f"🎉 امروز: {today_holiday} (تعطیل رسمی)")
    tomorrow_holiday = holiday_title(today_j + timedelta(days=1))
    if tomorrow_holiday:
        lines.append(f"📅 فردا: {tomorrow_holiday} (تعطیل رسمی)")
    if todays:
        lines.append("⏰ کارهای امروز:")
        lines.extend(f"• {r.text}" for r in todays)
    else:
        lines.append("یادآور امروز نداری.")
    try:
        news = await web_search_tool(deps.settings.tools).ainvoke({"query": "آخرین اخبار هوش مصنوعی امروز", "max_results": 3})
        news_text = str(news or "").strip()
        if not news_text or news_text == _UNAVAILABLE or news_text == "نتیجه‌ای یافت نشد.":
            lines += ["", "🤖 تازه‌ترین اخبار AI:", "امروز در دسترس نیست؛ کمی بعد دوباره تلاش کن."]
        else:
            lines += ["", "🤖 تازه‌ترین اخبار AI:", news_text[:1800]]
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
