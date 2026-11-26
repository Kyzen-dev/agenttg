"""Current date/time tool with Jalali (Persian) calendar support."""
from __future__ import annotations

from datetime import datetime

import jdatetime
from langchain_core.tools import BaseTool, tool

_WEEKDAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa_digits(text: str) -> str:
    return text.translate(_FA_DIGITS)


@tool
def current_datetime() -> str:
    """تاریخ و ساعت فعلی را به میلادی و شمسی (هجری شمسی) برمی‌گرداند. برای هر سؤال دربارهٔ «امروز/الان/تاریخ» از این ابزار استفاده کن."""
    now = datetime.now()
    j = jdatetime.datetime.fromgregorian(datetime=now)
    weekday = _WEEKDAYS[j.weekday()]
    raw = (
        f"امروز {weekday} {j.day} {j.j_months_fa[j.month - 1]} {j.year}؛ "
        f"ساعت {now:%H:%M}؛ تاریخ میلادی: {now:%Y-%m-%d}"
    )
    return _fa_digits(raw)


def current_datetime_tool() -> BaseTool:
    return current_datetime
