"""Fetch a URL and return clean readable text (capped)."""
from __future__ import annotations

import logging
import re
from html import unescape

import httpx
from langchain_core.tools import BaseTool, tool

logger = logging.getLogger(__name__)

MAX_CHARS = 8000
_UA = {"User-Agent": "AgentTg/0.1 (+https://github.com/agenttg)"}


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    text = unescape(html)
    return re.sub(r"\s+", " ", text).strip()


def fetch_url_tool(client_factory=httpx.AsyncClient) -> BaseTool:
    @tool
    async def fetch_url(url: str) -> str:
        """محتوای متنی یک صفحهٔ وب را می‌خواند. برای خواندن لینک‌هایی که کاربر می‌فرستد یا نتایج جستجو استفاده کن."""
        try:
            async with client_factory(timeout=15, headers=_UA, follow_redirects=True) as client:
                resp = await client.get(url)
                resp.raise_for_status()
        except Exception as exc:
            logger.warning("fetch_url failed for %s: %s", url, exc)
            return f"🔗 صفحه باز نشد: {type(exc).__name__}. لطفاً لینک را بررسی کنید."
        text = html_to_text(resp.text)
        if not text:
            return "🔗 صفحه متن قابل خواندنی نداشت."
        if len(text) > MAX_CHARS:
            return text[:MAX_CHARS] + " …[ادامه دارد]"
        return text

    return fetch_url
