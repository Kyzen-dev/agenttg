from datetime import datetime as real_datetime

import agenttg.tools.datetime_tool as dt_mod
from agenttg.tools.datetime_tool import current_datetime_tool


def test_current_datetime_returns_jalali(monkeypatch):
    class FakeDatetime:
        @staticmethod
        def now():
            return real_datetime(2026, 11, 26, 12, 0)

    monkeypatch.setattr(dt_mod, "datetime", FakeDatetime)
    tool = current_datetime_tool()
    out = tool.invoke({})
    assert "آذر ۱۴۰۵" in out
    assert "پنجشنبه" in out
    assert "۱۲:۰۰" in out
