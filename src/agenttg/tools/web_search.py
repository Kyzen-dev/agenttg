"""Web search tool: Tavily (LLM-optimised) with layered DuckDuckGo fallbacks.

زنجیرهٔ تلاش: Tavily ← کتابخانهٔ DDGS ← اسکرپ مستقیم lite.duckduckgo.com ←
API رسمی Instant Answer. روی آی‌پی دیتاسنتر (مثل Altare) DDGS معمولاً بلاک می‌شود،
پس هر مرحله جدا مدیریت و خطایش لاگ می‌شود تا مرحلهٔ بعدی شانس داشته باشد.
"""
from __future__ import annotations

import asyncio
import logging
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from ddgs import DDGS
from langchain_core.tools import BaseTool, tool

from agenttg.config import ToolSettings

logger = logging.getLogger(__name__)

TAVILY_URL = "https://api.tavily.com/search"
_UNAVAILABLE = "🔍 جستجو در دسترس نبود. لطفاً چند لحظه بعد دوباره امتحان کنید."
_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


def _format(items: list[dict]) -> str:
    blocks = []
    for item in items:
        title = item.get("title", "")
        url = item.get("url") or item.get("href", "")
        snippet = item.get("content") or item.get("body", "")
        blocks.append(f"{title}\n{url}\n{snippet}")
    return "\n---\n".join(blocks)[:4000] if blocks else "نتیجه‌ای یافت نشد."


async def _tavily(query: str, max_results: int, api_key: str, client_factory) -> str:
    async with client_factory(timeout=15) as client:
        for attempt in (1, 2):
            try:
                resp = await client.post(
                    TAVILY_URL,
                    json={"api_key": api_key, "query": query, "max_results": max_results},
                )
            except httpx.TimeoutException:
                if attempt == 1:
                    await asyncio.sleep(1.5)
                    continue
                raise
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == 1:
                    await asyncio.sleep(2)
                    continue
            resp.raise_for_status()
            return _format(resp.json().get("results", []))


async def _ddg(query: str, max_results: int, timeout: float = 15) -> str:
    def _run() -> str:
        return _format(DDGS().text(query, max_results=max_results))

    return await asyncio.wait_for(asyncio.to_thread(_run), timeout=timeout)


def _clean_ddg_href(href: str) -> str:
    if "uddg=" in href:
        values = parse_qs(urlparse(href).query).get("uddg") or []
        if values:
            return unquote(values[0])
    if href.startswith("//"):
        return "https:" + href
    return href


class _LiteParser(HTMLParser):
    """استخراج نتیجه‌ها از صفحهٔ lite.duckduckgo.com (لینک + خلاصه)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self._cur: dict | None = None
        self._capture: str | None = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = attr.get("class") or ""
        if tag == "a" and "result-link" in classes:
            self._cur = {"title": "", "url": _clean_ddg_href(attr.get("href") or ""), "content": ""}
            self._capture = "title"
        elif tag == "td" and "result-snippet" in classes and self._cur is not None:
            self._capture = "content"

    def handle_endtag(self, tag):
        if tag == "a" and self._capture == "title" and self._cur is not None:
            self.items.append(self._cur)
            self._capture = None
            # _cur را نگه دار تا td خلاصهٔ بعدی content همین آیتم را پر کند
        elif tag == "td" and self._capture == "content":
            self._capture = None

    def handle_data(self, data):
        if self._cur is not None and self._capture:
            self._cur[self._capture] += data


async def _ddg_lite(query: str, max_results: int) -> str:
    async with httpx.AsyncClient(timeout=15, headers=_UA) as client:
        resp = await client.get("https://lite.duckduckgo.com/lite/", params={"q": query})
        resp.raise_for_status()
        parser = _LiteParser()
        parser.feed(resp.text)
    items = [
        {**item, "title": item["title"].strip(), "content": item["content"].strip()}
        for item in parser.items
        if item["url"] and item["title"].strip()
    ][:max_results]
    if not items:
        raise ValueError("lite.duckduckgo.com returned no results")
    return _format(items)


async def _ddg_instant(query: str, max_results: int) -> str:
    async with httpx.AsyncClient(timeout=15, headers=_UA) as client:
        resp = await client.get(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
        )
        resp.raise_for_status()
        data = resp.json()
    items: list[dict] = []
    abstract = (data.get("AbstractText") or "").strip()
    abstract_url = data.get("AbstractURL") or ""
    if abstract and abstract_url:
        items.append(
            {"title": data.get("Heading") or query, "url": abstract_url, "content": abstract}
        )

    def _collect(topics):
        for topic in topics or []:
            if not isinstance(topic, dict):
                continue
            if topic.get("Topics"):
                _collect(topic["Topics"])
            elif topic.get("FirstURL") and topic.get("Text"):
                items.append(
                    {"title": topic.get("Text", "")[:80], "url": topic["FirstURL"], "content": topic["Text"]}
                )

    _collect(data.get("RelatedTopics") or [])
    if not items:
        raise ValueError("instant answer API returned no items")
    return _format(items[:max_results])


def web_search_tool(settings: ToolSettings, client_factory=httpx.AsyncClient) -> BaseTool:
    @tool
    async def web_search(query: str, max_results: int = 5) -> str:
        """جستجوی اینترنت برای اطلاعات به‌روز (خبر، قیمت، رویداد، منابع). خروجی شامل عنوان، لینک و خلاصهٔ هر نتیجه است."""
        max_results = max(1, min(max_results, 3))
        api_key = settings.tavily_api_key
        if api_key:
            try:
                return await _tavily(query, max_results, api_key, client_factory)
            except Exception as exc:
                logger.warning("Tavily failed, falling back to DuckDuckGo: %s", exc)
        stages = (
            ("ddgs", lambda: _ddg(query, max_results)),
            ("ddg-lite", lambda: _ddg_lite(query, max_results)),
            ("ddg-instant", lambda: _ddg_instant(query, max_results)),
        )
        for name, run in stages:
            try:
                out = await run()
            except Exception as exc:
                logger.warning("search stage %s failed: %s", name, exc)
                continue
            if out and out != "نتیجه‌ای یافت نشد.":
                return out
            logger.warning("search stage %s returned no results", name)
        return _UNAVAILABLE

    return web_search
