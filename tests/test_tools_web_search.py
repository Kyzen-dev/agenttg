import httpx
import pytest

from agenttg.config import ToolSettings
from agenttg.tools.web_search import web_search_tool

TAVILY_URL = "https://api.tavily.com/search"


class FakeDDGS:
    def __init__(self, results=None, error=None):
        self._results = results or []
        self._error = error

    def __call__(self, *args, **kwargs):
        return self

    def text(self, query, max_results=5):
        if self._error:
            raise self._error
        return self._results


async def test_tavily_success(respx_mock):
    respx_mock.post(TAVILY_URL).mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"title": "خبر هوش مصنوعی", "url": "https://example.com/ai", "content": "متن خبر"}]},
        )
    )
    tool = web_search_tool(ToolSettings(tavily_api_key="tv-key"))
    out = await tool.ainvoke({"query": "هوش مصنوعی"})
    assert "خبر هوش مصنوعی" in out
    assert "https://example.com/ai" in out


def _no_ddg_stages(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr("agenttg.tools.web_search._ddg_lite", broken)
    monkeypatch.setattr("agenttg.tools.web_search._gnews", broken)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_instant", broken)


async def test_fallback_to_ddg_on_tavily_error(respx_mock, monkeypatch):
    respx_mock.post(TAVILY_URL).mock(return_value=httpx.Response(500))
    _no_ddg_stages(monkeypatch)
    monkeypatch.setattr(
        "agenttg.tools.web_search.DDGS",
        FakeDDGS(results=[{"title": "نتیجهٔ داک‌داک‌گو", "href": "https://ddg.example", "body": "خلاصه"}]),
    )
    tool = web_search_tool(ToolSettings(tavily_api_key="tv-key"))
    out = await tool.ainvoke({"query": "تست"})
    assert "نتیجهٔ داک‌داک‌گو" in out
    assert "https://ddg.example" in out


async def test_ddg_used_when_no_key(monkeypatch):
    _no_ddg_stages(monkeypatch)
    monkeypatch.setattr(
        "agenttg.tools.web_search.DDGS",
        FakeDDGS(results=[{"title": "بدون کلید", "href": "https://x.example", "body": "b"}]),
    )
    tool = web_search_tool(ToolSettings(tavily_api_key=None))
    out = await tool.ainvoke({"query": "تست"})
    assert "بدون کلید" in out


async def test_both_fail_returns_persian_message(respx_mock, monkeypatch):
    respx_mock.post(TAVILY_URL).mock(return_value=httpx.Response(500))
    _no_ddg_stages(monkeypatch)
    monkeypatch.setattr("agenttg.tools.web_search.DDGS", FakeDDGS(error=RuntimeError("down")))
    tool = web_search_tool(ToolSettings(tavily_api_key="tv-key"))
    out = await tool.ainvoke({"query": "تست"})
    assert "🔍" in out


async def test_ddg_timeout_raises(monkeypatch):
    import asyncio
    import time

    from agenttg.tools.web_search import _ddg

    class SlowDDGS:
        def text(self, query, max_results=5):
            time.sleep(1)
            return []

    monkeypatch.setattr("agenttg.tools.web_search.DDGS", lambda: SlowDDGS())
    with pytest.raises(asyncio.TimeoutError):
        await _ddg("تست", 5, timeout=0.05)


async def test_search_races_fast_stage_and_caches(monkeypatch):
    import asyncio

    calls = {"ddg": 0, "lite": 0}

    async def slow_ddg(query, max_results, timeout=15):
        calls["ddg"] += 1
        await asyncio.sleep(5)
        return "کند"

    async def fast_lite(query, max_results):
        calls["lite"] += 1
        return "نتیجهٔ سریع\nhttps://fast.example\nخلاصه"

    async def broken_instant(query, max_results):
        raise RuntimeError("down")

    async def broken_gnews(query, max_results):
        raise RuntimeError("down")

    monkeypatch.setattr("agenttg.tools.web_search._ddg", slow_ddg)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_lite", fast_lite)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_instant", broken_instant)
    monkeypatch.setattr("agenttg.tools.web_search._gnews", broken_gnews)
    tool = web_search_tool(ToolSettings(tavily_api_key=None))
    first = await asyncio.wait_for(tool.ainvoke({"query": "خبر سریع"}), timeout=0.8)
    second = await asyncio.wait_for(tool.ainvoke({"query": "خبر سریع"}), timeout=0.8)
    assert "نتیجهٔ سریع" in first
    assert second == first
    assert calls["lite"] == 1  # بار دوم از کش برگشت
    assert calls["ddg"] == 1  # مرحلهٔ کند لغو شد


def test_search_queries_simplifies_instruction_prompts():
    from agenttg.tools.web_search import _search_queries

    qs = _search_queries("آخرین اخبار فناوری و گجت های امروز را با منبع بگو؛ تیترها را جدا بنویس.")
    assert "آخرین اخبار فناوری و گجت های امروز" in qs
    assert "اخبار فناوری" in qs
    assert _search_queries("قیمت دلار امروز") == ["قیمت دلار امروز"]


async def test_search_falls_back_to_broadened_query(monkeypatch):
    import asyncio

    seen = []

    async def lite(query, max_results):
        seen.append(query)
        if "گجت" in query or "را با منبع" in query:
            raise RuntimeError("no results")
        return "نتیجهٔ فناوری\nhttps://tech.example\nخلاصه"

    async def broken(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr("agenttg.tools.web_search._ddg_lite", lite)
    monkeypatch.setattr("agenttg.tools.web_search._gnews", broken)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_instant", broken)
    monkeypatch.setattr("agenttg.tools.web_search._ddg", broken)
    tool = web_search_tool(ToolSettings(tavily_api_key=None))
    out = await asyncio.wait_for(
        tool.ainvoke({"query": "آخرین اخبار فناوری و گجت های امروز را با منبع بگو"}),
        timeout=0.8,
    )
    assert "نتیجهٔ فناوری" in out
    assert "اخبار فناوری" in seen


async def test_gnews_parses_google_news_rss(respx_mock):
    from agenttg.tools.web_search import _gnews

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>خبر</title>'
        "<item><title>خبر داغ هوش مصنوعی</title><link>https://news.example/1</link>"
        "<description>منبع خبر</description></item>"
        "</channel></rss>"
    )
    respx_mock.get("https://news.google.com/rss/search").mock(
        return_value=httpx.Response(200, text=rss)
    )
    out = await _gnews("هوش مصنوعی", 3)
    assert "خبر داغ هوش مصنوعی" in out
    assert "https://news.example/1" in out


async def test_gnews_filters_unrelated_results(respx_mock):
    from agenttg.tools.web_search import _gnews

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>خبر</title>'
        "<item><title>Australia Superannuation Funds</title><link>https://news.example/9</link>"
        "<description>unrelated story</description></item>"
        "</channel></rss>"
    )
    respx_mock.get("https://news.google.com/rss/search").mock(
        return_value=httpx.Response(200, text=rss)
    )
    with pytest.raises(ValueError):
        await _gnews("قیمت دلار امروز", 3)


async def test_search_uses_gnews_when_ddg_stages_fail(monkeypatch):
    import asyncio

    async def slow_ddg(query, max_results, timeout=15):
        await asyncio.sleep(5)
        return "کند"

    async def broken(*args, **kwargs):
        raise RuntimeError("down")

    async def fast_gnews(query, max_results):
        return "خبر گوگل\nhttps://news.example/2\nجزئیات خبر"

    monkeypatch.setattr("agenttg.tools.web_search._ddg", slow_ddg)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_lite", broken)
    monkeypatch.setattr("agenttg.tools.web_search._ddg_instant", broken)
    monkeypatch.setattr("agenttg.tools.web_search._gnews", fast_gnews)
    tool = web_search_tool(ToolSettings(tavily_api_key=None))
    out = await asyncio.wait_for(tool.ainvoke({"query": "خبر مهم"}), timeout=0.8)
    assert "خبر گوگل" in out
