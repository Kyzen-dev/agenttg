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


async def test_fallback_to_ddg_on_tavily_error(respx_mock, monkeypatch):
    respx_mock.post(TAVILY_URL).mock(return_value=httpx.Response(500))
    monkeypatch.setattr(
        "agenttg.tools.web_search.DDGS",
        FakeDDGS(results=[{"title": "نتیجهٔ داک‌داک‌گو", "href": "https://ddg.example", "body": "خلاصه"}]),
    )
    tool = web_search_tool(ToolSettings(tavily_api_key="tv-key"))
    out = await tool.ainvoke({"query": "تست"})
    assert "نتیجهٔ داک‌داک‌گو" in out
    assert "https://ddg.example" in out


async def test_ddg_used_when_no_key(monkeypatch):
    monkeypatch.setattr(
        "agenttg.tools.web_search.DDGS",
        FakeDDGS(results=[{"title": "بدون کلید", "href": "https://x.example", "body": "b"}]),
    )
    tool = web_search_tool(ToolSettings(tavily_api_key=None))
    out = await tool.ainvoke({"query": "تست"})
    assert "بدون کلید" in out


async def test_both_fail_returns_persian_message(respx_mock, monkeypatch):
    respx_mock.post(TAVILY_URL).mock(return_value=httpx.Response(500))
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
