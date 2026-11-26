"""Web search tool: Tavily (LLM-optimised) with DuckDuckGo fallback."""
from __future__ import annotations

import asyncio
import logging

import httpx
from ddgs import DDGS
from langchain_core.tools import BaseTool, tool

from agenttg.config import ToolSettings

logger = logging.getLogger(__name__)

TAVILY_URL = "https://api.tavily.com/search"
_UNAVAILABLE = "🔍 جستجو در دسترس نبود. لطفاً چند لحظه بعد دوباره امتحان کنید."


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
            resp = await client.post(
                TAVILY_URL,
                json={"api_key": api_key, "query": query, "max_results": max_results},
            )
            if resp.status_code == 429 and attempt == 1:
                await asyncio.sleep(2)
                continue
            resp.raise_for_status()
            return _format(resp.json().get("results", []))


async def _ddg(query: str, max_results: int, timeout: float = 15) -> str:
    def _run() -> str:
        return _format(DDGS().text(query, max_results=max_results))

    return await asyncio.wait_for(asyncio.to_thread(_run), timeout=timeout)


def web_search_tool(settings: ToolSettings, client_factory=httpx.AsyncClient) -> BaseTool:
    @tool
    async def web_search(query: str, max_results: int = 5) -> str:
        """جستجوی اینترنت برای اطلاعات به‌روز (خبر، قیمت، رویداد، منابع). خروجی شامل عنوان، لینک و خلاصهٔ هر نتیجه است."""
        max_results = max(1, min(max_results, 10))
        api_key = settings.tavily_api_key
        if api_key:
            try:
                return await _tavily(query, max_results, api_key, client_factory)
            except Exception as exc:
                logger.warning("Tavily failed, falling back to DuckDuckGo: %s", exc)
        try:
            return await _ddg(query, max_results)
        except Exception as exc:
            logger.warning("DuckDuckGo search failed: %s", exc)
            return _UNAVAILABLE

    return web_search
