"""Daily 09:00 Tehran briefing: personalized, polished, source-resilient.

بخش‌های قابل کنترل توسط کاربر: مناسبت‌ها، یادآورها، هوا، بازار و اخبار AI.
همهٔ منابع موازی و با timeout کوتاه واکشی می‌شوند؛ خطای هر منبع فقط همان بخش را
حذف یا با جایگزین پر می‌کند و کل Briefing هرگز نمی‌خوابد.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
import jdatetime
from telegram.error import BadRequest

from agenttg.agent import Deps
from agenttg.telegram.keyboards import briefing_keyboard
from agenttg.tools.web_search import _UNAVAILABLE, web_search_tool

logger = logging.getLogger(__name__)

TEHRAN_TZ = ZoneInfo("Asia/Tehran")
_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

# --- بخش‌ها و تنظیمات کاربر -------------------------------------------------

BRIEFING_SECTIONS: list[tuple[str, str]] = [
    ("holidays", "🎉 مناسبت‌ها"),
    ("reminders", "⏰ یادآورها"),
    ("weather", "🌤 هوا"),
    ("market", "📈 بازار"),
    ("news", "🤖 اخبار AI"),
]
SECTION_LABELS = dict(BRIEFING_SECTIONS)
DEFAULT_SECTIONS: frozenset[str] = frozenset(SECTION_LABELS)
NEWS_COUNT_OPTIONS: tuple[int, ...] = (2, 3, 4, 5)
DEFAULT_NEWS_COUNT = 4

# شهرهای پشتیبانی‌شدهٔ هوا: کلید ← (برچسب فارسی، عرض، طول)
# شش شهر اول ترتیب چرخش تنظیمات Briefing را حفظ می‌کنند؛ بقیه برای جستجوی هوای شهرها هستند.
CITIES: dict[str, tuple[str, float, float]] = {
    "tehran": ("تهران", 35.6892, 51.3890),
    "mashhad": ("مشهد", 36.2605, 59.6168),
    "isfahan": ("اصفهان", 32.6546, 51.6680),
    "shiraz": ("شیراز", 29.5918, 52.5837),
    "tabriz": ("تبریز", 38.0800, 46.2919),
    "karaj": ("کرج", 35.8400, 50.9391),
    "ahvaz": ("اهواز", 31.3183, 48.6706),
    "qom": ("قم", 34.6401, 50.8764),
    "rasht": ("رشت", 37.2808, 49.5832),
    "kermanshah": ("کرمانشاه", 34.3142, 47.0650),
    "urmia": ("ارومیه", 37.5527, 45.0761),
    "bandar_abbas": ("بندرعباس", 27.1832, 56.2666),
    "yazd": ("یزد", 31.8974, 54.3569),
    "kerman": ("کرمان", 30.2839, 57.0834),
    "sari": ("ساری", 36.5633, 53.0601),
    "qazvin": ("قزوین", 36.2688, 50.0041),
    "hamedan": ("همدان", 34.7983, 48.5146),
    "zanjan": ("زنجان", 36.6736, 48.4787),
    "arak": ("اراک", 34.0917, 49.6892),
    "sanandaj": ("سنندج", 35.3219, 46.9862),
    "ardabil": ("اردبیل", 38.2498, 48.2933),
    "bushehr": ("بوشهر", 28.9234, 50.8203),
}

# تعطیلات رسمی ۱۴۰۵ (کلید: (ماه، روز) شمسی ← عنوان)؛ fallback وقتی API در دسترس نیست.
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
    (10, 2): "ولادت امام علی (ع) و روز پدر",
    (10, 16): "مبعث حضرت پیامبر (ص)",
    (11, 4): "نیمهٔ شعبان ـ ولادت امام زمان (عج)",
    (11, 22): "پیروزی انقلاب اسلامی",
    (12, 9): "شهادت امیرالمؤمنین علی (ع)",
    (12, 19): "عید سعید فطر",
    (12, 20): "تعطیل عید سعید فطر",
    (12, 29): "روز ملی شدن صنعت نفت",
}


@dataclass(frozen=True)
class BriefingPrefs:
    enabled: bool
    sections: set[str]
    news_count: int
    city: str


@dataclass
class NewsItem:
    title: str
    url: str = ""
    summary: str = ""
    source: str = ""
    published: datetime | None = None


# --- کش کوتاه‌مدت مشترک بین کاربران ----------------------------------------

_CACHE: dict[str, tuple[float, Any]] = {}


def clear_briefing_cache() -> None:
    """پاک‌کردن کش (برای تست‌ها و به‌روزرسانی اجباری)."""
    _CACHE.clear()


async def _cached(key: str, ttl: float, factory, *, force: bool = False):
    if not force:
        entry = _CACHE.get(key)
        if entry is not None and time.monotonic() - entry[0] < ttl:
            return entry[1]
    value = await factory()
    _CACHE[key] = (time.monotonic(), value)
    return value


# --- زمان، تاریخ و اعداد فارسی ----------------------------------------------


def _now_tehran() -> datetime:
    return datetime.now(TEHRAN_TZ)


def _fa_digits(value: object) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _fa_int(value: int) -> str:
    return _fa_digits(f"{int(value):,}").replace(",", "٬")


def _fa_time(dt: datetime) -> str:
    return _fa_digits(dt.astimezone(TEHRAN_TZ).strftime("%H:%M"))


_GREGORIAN_MONTHS_FA = [
    "ژانویه",
    "فوریه",
    "مارس",
    "آوریل",
    "مه",
    "ژوئن",
    "ژوئیه",
    "اوت",
    "سپتامبر",
    "اکتبر",
    "نوامبر",
    "دسامبر",
]
_WEEKDAYS_FA = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]


def _jalali_date(greg_date) -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=greg_date)


def _format_jalali_date(greg_date) -> str:
    j = _jalali_date(greg_date)
    return (
        f"{_WEEKDAYS_FA[j.weekday()]} {_fa_digits(j.day)} "
        f"{j.j_months_fa[j.month - 1]} {_fa_digits(j.year)}"
    )


def _format_gregorian_date(greg_date) -> str:
    return (
        f"{_fa_digits(greg_date.day)} {_GREGORIAN_MONTHS_FA[greg_date.month - 1]} "
        f"{_fa_digits(greg_date.year)}"
    )


def _today_jalali() -> str:
    return _format_jalali_date(_now_tehran().date())


def _greeting(now: datetime) -> str:
    hour = now.astimezone(TEHRAN_TZ).hour
    if 5 <= hour < 12:
        return "صبح بخیر ☀️"
    if 12 <= hour < 17:
        return "وقت بخیر 🌤"
    if 17 <= hour < 21:
        return "عصر بخیر 🌇"
    return "شب بخیر 🌙"


# --- تنظیمات Briefing -------------------------------------------------------


def _pref_raw(state: dict, stored: dict, key: str):
    value = state.get(key)
    if value not in (None, ""):
        return value
    value = stored.get(key)
    return value if value not in (None, "") else None


def _parse_sections(raw: str | None) -> set[str]:
    if raw is None:
        return set(DEFAULT_SECTIONS)
    raw = str(raw).strip()
    if not raw or raw == "none":
        return set()
    return {part.strip() for part in raw.split(",") if part.strip() in SECTION_LABELS}


def _serialize_sections(sections: set[str]) -> str:
    ordered = [key for key, _ in BRIEFING_SECTIONS if key in sections]
    return ",".join(ordered) or "none"


async def load_briefing_prefs(deps: Deps, user_id: int) -> BriefingPrefs:
    stored: dict = {}
    store = getattr(deps, "settings_store", None)
    if store is not None:
        stored = await store.get(user_id)
    state = deps.user_state.get(user_id, {})

    enabled_raw = _pref_raw(state, stored, "briefing_enabled")
    enabled = enabled_raw != "off" and enabled_raw is not False

    sections_raw = _pref_raw(state, stored, "briefing_sections")
    sections = _parse_sections(sections_raw) if sections_raw is not None else set(DEFAULT_SECTIONS)

    news_raw = _pref_raw(state, stored, "briefing_news_count")
    try:
        news_count = int(news_raw) if news_raw is not None else DEFAULT_NEWS_COUNT
    except (TypeError, ValueError):
        news_count = DEFAULT_NEWS_COUNT
    if news_count not in NEWS_COUNT_OPTIONS:
        news_count = DEFAULT_NEWS_COUNT

    city_raw = _pref_raw(state, stored, "briefing_city")
    city = str(city_raw) if city_raw in CITIES else "tehran"

    return BriefingPrefs(
        enabled=enabled,
        sections=sections,
        news_count=news_count,
        city=city,
    )


async def _save_pref(deps: Deps, user_id: int, **fields) -> None:
    state = deps.user_state.setdefault(user_id, {})
    for key, value in fields.items():
        if value is None:
            state.pop(key, None)
        else:
            state[key] = value
    store = getattr(deps, "settings_store", None)
    if store is not None:
        values = {key: value for key, value in fields.items() if value not in (None, "")}
        if values:
            await store.set(user_id, **values)


async def set_briefing_enabled(deps: Deps, user_id: int, enabled: bool) -> BriefingPrefs:
    await _save_pref(deps, user_id, briefing_enabled="on" if enabled else "off")
    return await load_briefing_prefs(deps, user_id)


async def toggle_briefing_section(deps: Deps, user_id: int, section: str) -> BriefingPrefs:
    if section not in SECTION_LABELS:
        return await load_briefing_prefs(deps, user_id)
    prefs = await load_briefing_prefs(deps, user_id)
    sections = set(prefs.sections)
    if section in sections:
        sections.remove(section)
    else:
        sections.add(section)
    await _save_pref(deps, user_id, briefing_sections=_serialize_sections(sections))
    return await load_briefing_prefs(deps, user_id)


async def cycle_briefing_news_count(deps: Deps, user_id: int) -> BriefingPrefs:
    prefs = await load_briefing_prefs(deps, user_id)
    try:
        idx = NEWS_COUNT_OPTIONS.index(prefs.news_count)
    except ValueError:
        idx = len(NEWS_COUNT_OPTIONS) - 1
    next_count = NEWS_COUNT_OPTIONS[(idx + 1) % len(NEWS_COUNT_OPTIONS)]
    await _save_pref(deps, user_id, briefing_news_count=str(next_count))
    return await load_briefing_prefs(deps, user_id)


async def cycle_briefing_city(deps: Deps, user_id: int) -> BriefingPrefs:
    prefs = await load_briefing_prefs(deps, user_id)
    keys = list(CITIES)
    idx = keys.index(prefs.city) if prefs.city in keys else 0
    next_city = keys[(idx + 1) % len(keys)]
    await _save_pref(deps, user_id, briefing_city=next_city)
    return await load_briefing_prefs(deps, user_id)


async def reset_briefing_prefs(deps: Deps, user_id: int) -> BriefingPrefs:
    await _save_pref(
        deps,
        user_id,
        briefing_enabled="on",
        briefing_sections=_serialize_sections(set(DEFAULT_SECTIONS)),
        briefing_news_count=str(DEFAULT_NEWS_COUNT),
        briefing_city="tehran",
    )
    return await load_briefing_prefs(deps, user_id)


def briefing_section_rows(prefs: BriefingPrefs) -> list[tuple[str, str, bool]]:
    return [(key, label, key in prefs.sections) for key, label in BRIEFING_SECTIONS]


def briefing_city_label(city: str) -> str:
    return CITIES.get(city, CITIES["tehran"])[0]


def briefing_settings_text(prefs: BriefingPrefs) -> str:
    city_name = briefing_city_label(prefs.city)
    lines = [
        "⚙️ تنظیمات Briefing روزانه",
        "",
        f"🔔 ارسال خودکار: {'روشن ✓' if prefs.enabled else 'خاموش'} · هر روز ۰۹:۰۰ تهران",
        "",
        "بخش‌های Briefing تو:",
    ]
    for key, label in BRIEFING_SECTIONS:
        mark = "✅" if key in prefs.sections else "⬜"
        suffix = ""
        if key == "weather":
            suffix = f" — {city_name}"
        elif key == "news":
            suffix = f" — {_fa_digits(prefs.news_count)} خبر"
        lines.append(f"{mark} {label}{suffix}")
    lines += [
        "",
        f"📰 تعداد اخبار AI: {_fa_digits(prefs.news_count)} خبر",
        f"🏙 شهر هوا: {city_name}",
        "",
        "هر بخش را با دکمه‌های زیر روشن یا خاموش کن؛ تنظیمات همان لحظه ذخیره می‌شود.",
    ]
    return "\n".join(lines)


# --- واکشی شبکه -------------------------------------------------------------


async def _fetch_text(url: str, timeout: float = 8.0, params: dict | None = None) -> str:
    async with httpx.AsyncClient(timeout=timeout, headers=_UA, follow_redirects=True) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.text


async def _fetch_json(url: str, timeout: float = 8.0, params: dict | None = None):
    async with httpx.AsyncClient(timeout=timeout, headers=_UA, follow_redirects=True) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


# --- مناسبت‌ها --------------------------------------------------------------


def holiday_title(day) -> str | None:
    """عنوان تعطیل رسمی یک تاریخ شمسی (fallback دادهٔ ۱۴۰۵)؛ وگرنه None."""
    if getattr(day, "year", None) != 1405:
        return None
    return HOLIDAYS_1405.get((day.month, day.day))


def parse_holidays(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    titles: list[str] = []
    events = payload.get("events")
    if isinstance(events, list):
        for event in events:
            if not isinstance(event, dict):
                continue
            desc = " ".join(str(event.get("description") or "").split())
            if not desc or desc.startswith("["):
                continue
            if event.get("is_holiday") is True and desc not in titles:
                titles.append(desc)
    if not titles and payload.get("is_holiday") is True:
        titles.append("تعطیل رسمی")
    return titles


async def _holidays_for(greg_date, *, force: bool = False) -> list[str]:
    jdate = _jalali_date(greg_date)
    key = f"holiday:{jdate.year}-{jdate.month}-{jdate.day}"

    async def load() -> list[str]:
        url = f"https://holidayapi.ir/jalali/{jdate.year}/{jdate.month}/{jdate.day}"
        try:
            payload = await _fetch_json(url, timeout=6.0)
            return parse_holidays(payload)
        except Exception as exc:
            logger.debug("holiday api failed for %s: %s", jdate, exc)
            fallback = holiday_title(jdate)
            return [fallback] if fallback else []

    return await _cached(key, 6 * 3600, load, force=force)


async def _holiday_lines(now: datetime, force: bool) -> str:
    today = now.astimezone(TEHRAN_TZ).date()
    tomorrow = today + timedelta(days=1)
    today_titles, tomorrow_titles = await asyncio.gather(
        _holidays_for(today, force=force),
        _holidays_for(tomorrow, force=force),
        return_exceptions=True,
    )
    lines: list[str] = []
    if isinstance(today_titles, list) and today_titles:
        titles = "، ".join(html.escape(title) for title in today_titles)
        lines.append(f"<blockquote>🎉 <b>امروز:</b> {titles} — تعطیل رسمی</blockquote>")
    if isinstance(tomorrow_titles, list) and tomorrow_titles:
        titles = "، ".join(html.escape(title) for title in tomorrow_titles)
        lines.append(f"📅 <b>فردا:</b> {titles} (تعطیل رسمی)")
    return "\n".join(lines)


# --- یادآورها ---------------------------------------------------------------


async def _reminders_section(deps: Deps, user_id: int, now: datetime) -> str:
    lines = ["⏰ <b>برنامهٔ امروز</b>"]
    rows = []
    store = getattr(deps, "reminders", None)
    if store is not None:
        try:
            rows = await store.list_for_user(user_id)
        except Exception as exc:
            logger.warning("briefing reminders load failed: %s", exc)
    today = now.astimezone(TEHRAN_TZ).date()
    todays: list[tuple[datetime, Any]] = []
    for reminder in rows:
        if not getattr(reminder, "enabled", False):
            continue
        try:
            when = datetime.fromtimestamp(reminder.next_run_at_utc, tz=TEHRAN_TZ)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if when.date() == today:
            todays.append((when, reminder))
    todays.sort(key=lambda pair: pair[0])

    if not todays:
        lines.append("✅ امروز یادآوری‌ای نداری.")
        return "\n".join(lines)

    recurrence = {"daily": " (روزانه)", "weekly": " (هفتگی)", "once": ""}
    for when, reminder in todays[:8]:
        text = html.escape(" ".join(str(reminder.text).split()))
        suffix = recurrence.get(str(getattr(reminder, "recurrence", "once")), "")
        lines.append(f"• <b>{_fa_time(when)}</b> — {text}{suffix}")
    if len(todays) > 8:
        lines.append(f"<i>… و {_fa_digits(len(todays) - 8)} یادآور دیگر</i>")
    return "\n".join(lines)


# --- هوا --------------------------------------------------------------------

_WEATHER_CODES: dict[int, tuple[str, str]] = {
    0: ("☀️", "صاف"),
    1: ("🌤", "کمی ابری"),
    2: ("⛅", "نیمه‌ابری"),
    3: ("☁️", "ابری"),
    45: ("🌫", "مه‌آلود"),
    48: ("🌫", "مه‌آلود"),
    51: ("🌦", "نم‌نم باران"),
    53: ("🌦", "نم‌نم باران"),
    55: ("🌦", "نم‌نم باران"),
    56: ("🌦", "نم‌نم باران"),
    57: ("🌦", "نم‌نم باران"),
    61: ("🌧", "بارانی"),
    63: ("🌧", "بارانی"),
    65: ("🌧", "بارانی"),
    66: ("🌧", "بارانی"),
    67: ("🌧", "بارانی"),
    71: ("🌨", "برفی"),
    73: ("🌨", "برفی"),
    75: ("🌨", "برفی"),
    77: ("🌨", "برفی"),
    80: ("🌦", "رگبار پراکنده"),
    81: ("🌦", "رگبار پراکنده"),
    82: ("🌧", "رگبار شدید"),
    85: ("🌨", "بارش برف"),
    86: ("🌨", "بارش برف"),
    95: ("⛈", "رعدوبرق"),
    96: ("⛈", "رعدوبرق"),
    99: ("⛈", "رعدوبرق"),
}


def _weather_info(code: int) -> tuple[str, str]:
    return _WEATHER_CODES.get(int(code or 0), ("🌡", "نامشخص"))


def _to_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def parse_weather(payload: object) -> dict | None:
    if not isinstance(payload, dict):
        return None
    current = payload.get("current")
    if not isinstance(current, dict):
        return None
    temp = _to_float(current.get("temperature_2m"))
    if temp is None:
        return None
    code_raw = _to_float(current.get("weather_code"))
    code = int(code_raw) if code_raw is not None else 0
    daily = payload.get("daily") if isinstance(payload.get("daily"), dict) else {}

    def day_value(key: str, index: int) -> float | None:
        values = daily.get(key)
        if not isinstance(values, list) or len(values) <= index:
            return None
        return _to_float(values[index])

    def round_or_none(value: float | None) -> int | None:
        return int(round(value)) if value is not None else None

    precip_raw = day_value("precipitation_probability_max", 0)
    tomorrow_code_raw = day_value("weather_code", 1)
    return {
        "temp": int(round(temp)),
        "code": code,
        "max": round_or_none(day_value("temperature_2m_max", 0)),
        "min": round_or_none(day_value("temperature_2m_min", 0)),
        "precip": round_or_none(precip_raw),
        "tomorrow_code": int(tomorrow_code_raw) if tomorrow_code_raw is not None else None,
        "tomorrow_max": round_or_none(day_value("temperature_2m_max", 1)),
        "tomorrow_min": round_or_none(day_value("temperature_2m_min", 1)),
    }


def _fmt_temp(value: int | None) -> str:
    if value is None:
        return "—"
    if value < 0:
        return f"−{_fa_digits(abs(value))}°"
    return f"{_fa_digits(value)}°"


def _weather_advice(info: dict) -> str:
    precip = info.get("precip")
    if precip is not None and precip >= 40:
        return "☔ امروز چتر یادت نره."
    high = info.get("max")
    if high is not None and high >= 35:
        return "🥤 گرمای شدید؛ آب و سایه یادت نره."
    low = info.get("min")
    if low is not None and low <= 3:
        return "🧥 هوا سرده، لباس گرم بپوش."
    return "🚶 هوا برای بیرون‌رفتن مناسبه."


async def _fetch_weather(city_key: str, *, force: bool = False) -> dict:
    _, lat, lon = CITIES.get(city_key, CITIES["tehran"])
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
        "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"
        "&timezone=Asia%2FTehran&forecast_days=2"
    )

    async def load() -> dict:
        info = parse_weather(await _fetch_json(url, timeout=6.0))
        if info is None:
            raise ValueError("weather payload invalid")
        return info

    return await _cached(f"weather:{city_key}", 600, load, force=force)


def _render_weather(info: dict, city_label: str) -> str:
    emoji, description = _weather_info(info.get("code", 0))
    lines = [
        f"🌤 <b>هوای {html.escape(city_label)}</b>",
        f"{emoji} {_fmt_temp(info.get('temp'))} · {description}",
    ]
    details = []
    if info.get("max") is not None:
        details.append(f"بیشینه {_fmt_temp(info['max'])}")
    if info.get("min") is not None:
        details.append(f"کمینه {_fmt_temp(info['min'])}")
    if info.get("precip") is not None:
        details.append(f"بارش {_fa_digits(info['precip'])}٪")
    if details:
        lines.append(" · ".join(details))
    if info.get("tomorrow_max") is not None:
        t_emoji, _ = _weather_info(info.get("tomorrow_code") or 0)
        tomorrow_line = f"فردا: {t_emoji} {_fmt_temp(info['tomorrow_max'])}"
        if info.get("tomorrow_min") is not None:
            tomorrow_line += f" / {_fmt_temp(info['tomorrow_min'])}"
        lines.append(tomorrow_line)
    lines.append(_weather_advice(info))
    return "\n".join(lines)


async def _weather_section(city_key: str, force: bool) -> str | None:
    try:
        info = await _fetch_weather(city_key, force=force)
    except Exception as exc:
        logger.warning("briefing weather failed: %s", exc)
        return None
    city_label = CITIES.get(city_key, CITIES["tehran"])[0]
    return _render_weather(info, city_label)


# --- بازار ------------------------------------------------------------------

# نرخ‌های TGJU برای دلار/یورو/طلا به ریال‌اند؛ تقسیم بر ۱۰ آن‌ها را تومان می‌کند.
MARKET_ITEMS: tuple[tuple[str, str, str, str, float], ...] = (
    ("price_dollar_rl", "دلار", "💵", "تومان", 10.0),
    ("price_eur", "یورو", "💶", "تومان", 10.0),
    ("geram18", "طلای ۱۸ عیار", "🪙", "تومان", 10.0),
    ("crypto-bitcoin", "بیت‌کوین", "₿", "دلار", 1.0),
)


def _format_change(dp: float, direction: str) -> str:
    if abs(dp) < 0.05:
        return ""
    arrow = "▲" if (dp > 0 or direction == "high") else "▼"
    pct = _fa_digits(f"{abs(dp):.1f}").replace(".", "٫")
    return f"{arrow} {pct}٪"


def parse_market(payload: object) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    current = payload.get("current")
    if not isinstance(current, dict):
        return []
    items: list[dict] = []
    for key, label, emoji, unit, divisor in MARKET_ITEMS:
        row = current.get(key)
        if not isinstance(row, dict):
            continue
        raw = _to_float(row.get("p"))
        if raw is None:
            continue
        value = raw / divisor
        dp = _to_float(row.get("dp")) or 0.0
        direction = str(row.get("dt") or "").lower()
        items.append(
            {
                "key": key,
                "label": label,
                "emoji": emoji,
                "value": _fa_int(int(round(value))),
                "unit": unit,
                "change": _format_change(dp, direction),
            }
        )
    return items


def brief_market(items: list[dict]) -> str:
    lines = ["📈 <b>بازار</b> <i>· آخرین نرخ‌ها</i>"]
    for item in items:
        line = f"{item['emoji']} <b>{item['label']}:</b> {item['value']} {item['unit']}"
        if item.get("change"):
            line += f" <i>{item['change']}</i>"
        lines.append(line)
    return "\n".join(lines)


async def get_market_items(*, force: bool = False) -> list[dict]:
    """نرخ‌های زندهٔ بازار از TGJU با کش کوتاه‌مدت (مشترک بین Briefing و تحقیق/Inline)."""

    async def load() -> list[dict]:
        items = parse_market(await _fetch_json("https://call1.tgju.org/ajax.json", timeout=7.0))
        if not items:
            raise ValueError("market payload empty")
        return items

    return await _cached("market", 300, load, force=force)


async def _market_section(force: bool) -> str | None:
    try:
        items = await get_market_items(force=force)
    except Exception as exc:
        logger.warning("briefing market failed: %s", exc)
        return None
    return brief_market(items)


# --- اخبار هوش مصنوعی --------------------------------------------------------

FEEDS: tuple[tuple[str, str], ...] = (
    ("https://www.zoomit.ir/feed/", "زومیت"),
    ("https://digiato.com/feed", "دیجیاتو"),
)

_AI_TOPIC = re.compile(
    r"(?:هوش[\s\u200c-]*مصنوعی|چت[\s\u200c-]*جی[\s\u200c-]*پی[\s\u200c-]*تی|"
    r"ChatGPT|OpenAI|GPT(?:-?\d+)?|Gemini|جمنای|Claude|کلود|DeepSeek|دیپ[\s\u200c-]*سیک|"
    r"Copilot|کاپایلوت|مدل[\s\u200c-]*های?[\s\u200c-]*زبانی|"
    r"عامل[\s\u200c-]*های[\s\u200c-]*هوش[\s\u200c-]*مصنوعی|ایجن(?:ت|ت‌های)[\s\u200c-]*هوش|"
    r"Midjourney|Sora|Grok|گراک|Anthropic|انتروپیک|Nvidia|انویدیا|"
    r"(?<![A-Za-z])AI(?![A-Za-z])|artificial[\s-]+intelligence|(?<![A-Za-z])LLM(?![A-Za-z]))",
    re.IGNORECASE,
)

_WS_RE = re.compile(r"\s+")


def _clean_text(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    return _WS_RE.sub(" ", text).strip()


def _clean_summary(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s*The post .*? appeared first on .*$", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = text.replace("\xa0", " ")
    return _WS_RE.sub(" ", text).strip()


def _shorten(text: str, limit: int = 140) -> str:
    text = _WS_RE.sub(" ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" .،,;:؛") + "…"


def _normalize_title(title: str) -> str:
    return re.sub(r"[^\w\u0600-\u06FF]+", "", (title or "").lower())


def _parse_rss_date(raw: str) -> datetime | None:
    value = (raw or "").strip()
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _rss_nodes(xml_text: str) -> list[ET.Element]:
    try:
        root = ET.fromstring((xml_text or "").strip())
    except ET.ParseError:
        return []
    return [node for node in root.iter() if node.tag.rsplit("}", 1)[-1].lower() == "item"]


def _node_text(node: ET.Element, tag: str) -> str:
    for child in node:
        if child.tag.rsplit("}", 1)[-1].lower() == tag:
            return "".join(child.itertext()).strip()
    return ""


def parse_feed_items(xml_text: str, source_name: str, *, require_ai: bool = True) -> list[NewsItem]:
    items: list[NewsItem] = []
    seen: set[str] = set()
    for node in _rss_nodes(xml_text):
        title = _clean_text(_node_text(node, "title"))
        url = _clean_text(_node_text(node, "link")) or _clean_text(_node_text(node, "guid"))
        summary = _clean_summary(_node_text(node, "description"))
        node_source = _clean_text(_node_text(node, "source"))
        if source_name == "Google News" and node_source:
            source = node_source
        else:
            source = source_name or node_source or "خبر"
        published = _parse_rss_date(
            _node_text(node, "pubDate") or _node_text(node, "published") or _node_text(node, "updated")
        )
        if not title or not url:
            continue
        if source and title.endswith(f" - {source}"):
            title = title[: -(len(source) + 3)].strip()
        if require_ai and not _AI_TOPIC.search(f"{title} {summary}"):
            continue
        normalized = _normalize_title(title)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        items.append(
            NewsItem(
                title=title,
                url=url,
                summary=_shorten(summary),
                source=source,
                published=published,
            )
        )
    return items


def parse_search_items(text: str) -> list[NewsItem]:
    if not text or text.strip() in (_UNAVAILABLE, "نتیجه‌ای یافت نشد."):
        return []
    items: list[NewsItem] = []
    for block in text.split("\n---\n"):
        lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
        if not lines:
            continue
        title = _clean_text(lines[0])
        url = next(
            (line.split()[0] for line in lines[1:] if line.startswith(("http://", "https://"))),
            "",
        )
        summary_parts = [
            line for line in lines[1:] if not line.startswith(("http://", "https://"))
        ]
        host = urlparse(url).netloc.replace("www.", "") if url else ""
        items.append(
            NewsItem(
                title=title,
                url=url,
                summary=_shorten(_clean_text(" ".join(summary_parts))),
                source=host or "جستجوی وب",
                published=None,
            )
        )
    return items


def _select_news(items: list[NewsItem], count: int) -> list[NewsItem]:
    seen: set[str] = set()
    unique: list[NewsItem] = []
    for item in items:
        if not item.title.strip():
            continue
        key = _normalize_title(item.title)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    unique.sort(
        key=lambda item: item.published.timestamp() if item.published else float("-inf"),
        reverse=True,
    )
    return unique[:count]


def render_news(items: list[NewsItem]) -> str:
    lines = ["🤖 <b>اخبار هوش مصنوعی</b>", ""]
    for index, item in enumerate(items, 1):
        title = html.escape(item.title.strip())
        url = item.url.strip()
        if url.startswith(("http://", "https://")):
            head = f'<a href="{html.escape(url, quote=True)}">{title}</a>'
        else:
            head = title
        lines.append(f"{_fa_digits(index)}. <b>{head}</b>")
        if item.summary:
            lines.append(html.escape(item.summary))
        if item.source:
            lines.append(f"<i>منبع: {html.escape(item.source)}</i>")
        lines.append("")
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


async def _fetch_news_items(*, force: bool = False) -> list[NewsItem]:
    async def load() -> list[NewsItem]:
        results = await asyncio.gather(
            *(_fetch_text(url, timeout=7.0) for url, _ in FEEDS),
            return_exceptions=True,
        )
        collected: list[NewsItem] = []
        for (url, name), result in zip(FEEDS, results, strict=True):
            if isinstance(result, Exception):
                logger.warning("briefing feed %s failed: %s", url, result)
                continue
            collected.extend(parse_feed_items(str(result), name))
        if collected:
            return collected

        params = {"q": "هوش مصنوعی when:2d", "hl": "fa", "gl": "IR", "ceid": "IR:fa"}
        try:
            xml_text = await _fetch_text(
                "https://news.google.com/rss/search", timeout=7.0, params=params
            )
            google_items = parse_feed_items(xml_text, "Google News", require_ai=False)
            if google_items:
                return google_items
        except Exception as exc:
            logger.warning("briefing google news failed: %s", exc)
        raise RuntimeError("no news source returned items")

    return await _cached("news", 600, load, force=force)


async def _news_section(deps: Deps, count: int, force: bool) -> str:
    try:
        items = await _fetch_news_items(force=force)
        selected = _select_news(items, count)
        if selected:
            return render_news(selected)
    except Exception as exc:
        logger.warning("briefing news feeds failed: %s", exc)

    try:
        searcher = web_search_tool(deps.settings.tools)
        raw = await searcher.ainvoke(
            {"query": "آخرین اخبار هوش مصنوعی امروز", "max_results": max(3, count)}
        )
        selected = _select_news(parse_search_items(str(raw or "")), count)
        if selected:
            return render_news(selected)
    except Exception as exc:
        logger.warning("briefing search fallback failed: %s", exc)
    return "🤖 <b>اخبار هوش مصنوعی</b>\nفعلاً در دسترس نیست؛ کمی بعد دوباره تلاش کن."


# --- ساخت و ارسال Briefing --------------------------------------------------


async def build_briefing(deps: Deps, user_id: int, *, force_refresh: bool = False) -> str:
    prefs = await load_briefing_prefs(deps, user_id)
    now = _now_tehran().astimezone(TEHRAN_TZ)
    today = now.date()
    header = [
        f"🌅 <b>Briefing امروز</b> — {_greeting(now)}",
        f"🗓 {_format_jalali_date(today)} · {_format_gregorian_date(today)}",
    ]
    parts = ["\n".join(header)]

    if not prefs.sections:
        parts.append(
            "🔕 همهٔ بخش‌های Briefing خاموش‌اند. از ⚙️ تنظیمات Briefing بخش‌های دلخواهت را روشن کن."
        )
    else:
        tasks: dict[str, Any] = {}
        if "holidays" in prefs.sections:
            tasks["holidays"] = _holiday_lines(now, force_refresh)
        if "reminders" in prefs.sections:
            tasks["reminders"] = _reminders_section(deps, user_id, now)
        if "weather" in prefs.sections:
            tasks["weather"] = _weather_section(prefs.city, force_refresh)
        if "market" in prefs.sections:
            tasks["market"] = _market_section(force_refresh)
        if "news" in prefs.sections:
            tasks["news"] = _news_section(deps, prefs.news_count, force_refresh)

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for key, result in zip(tasks.keys(), results, strict=True):
            if isinstance(result, Exception):
                logger.warning("briefing section %s failed: %s", key, result)
                continue
            if result:
                parts.append(str(result))

    return "\n\n".join(part for part in parts if part).strip()


def plain_briefing_text(html_text: str) -> str:
    """حذف تگ‌های HTML برای fallback متنی تلگرام."""
    return html.unescape(re.sub(r"<[^>]+>", "", html_text))


async def send_briefing_text(bot, chat_id: int, text: str) -> bool:
    """ارسال متن HTML با fallback خودکار به متن ساده در صورت خطای parse تلگرام."""
    try:
        await bot.send_message(
            chat_id,
            text,
            parse_mode="HTML",
            reply_markup=briefing_keyboard(),
            disable_web_page_preview=True,
        )
        return True
    except BadRequest as exc:
        message = str(exc).lower()
        if "parse" not in message and "entit" not in message:
            raise
        await bot.send_message(
            chat_id,
            plain_briefing_text(text),
            reply_markup=briefing_keyboard(),
        )
        return True


async def send_briefing(deps: Deps, user_id: int, bot, *, force_refresh: bool = False) -> bool:
    try:
        text = await build_briefing(deps, user_id, force_refresh=force_refresh)
        return await send_briefing_text(bot, user_id, text)
    except Exception as exc:
        logger.warning("briefing send failed for %s: %s", user_id, exc)
        return False


def _seconds_until_next_9am() -> float:
    now = datetime.now(TEHRAN_TZ)
    target = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return max(1.0, (target - now).total_seconds())


async def is_briefing_enabled(deps: Deps, user_id: int) -> bool:
    return (await load_briefing_prefs(deps, user_id)).enabled


async def briefing_recipients(deps: Deps) -> set[int]:
    """گیرندگان Briefing: ادمین‌ها، مجازها و همهٔ کاربرانی که در چت خصوصی تعامل داشته‌اند."""
    recipients = set(deps.settings.bot.admin_ids) | set(deps.settings.bot.allowed_user_ids)
    store = getattr(deps, "settings_store", None)
    if store is not None:
        try:
            recipients |= set(await store.list_known_users())
        except Exception as exc:
            logger.warning("briefing recipients load failed: %s", exc)
    return recipients


async def run_briefing_for_all(deps: Deps, bot) -> int:
    """یک دور ارسال روزانه؛ خطای یک کاربر بقیه را متوقف نمی‌کند. تعداد ارسال را برمی‌گرداند."""
    sent = 0
    store = getattr(deps, "settings_store", None)
    for user_id in await briefing_recipients(deps):
        try:
            if store is not None and hasattr(store, "is_blocked") and await store.is_blocked(user_id):
                continue
            prefs = await load_briefing_prefs(deps, user_id)
            if prefs.enabled and prefs.sections:
                if await send_briefing(deps, user_id, bot):
                    sent += 1
        except Exception as exc:
            logger.warning("briefing cycle failed for %s: %s", user_id, exc)
    return sent


async def daily_briefing_loop(deps: Deps, bot) -> None:
    while True:
        await asyncio.sleep(_seconds_until_next_9am())
        try:
            await run_briefing_for_all(deps, bot)
        except Exception as exc:
            logger.warning("briefing daily cycle failed: %s", exc)
