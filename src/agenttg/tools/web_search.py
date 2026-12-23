"""Web search tool: Tavily (LLM-optimised) with parallel DuckDuckGo/Google News fallbacks.

زنجیرهٔ تلاش: Tavily ← مسابقهٔ هم‌زمان بین lite.duckduckgo.com، خور خبری Google News،
کتابخانهٔ DDGS و API رسمی Instant Answer. اولین نتیجهٔ غیرخالی برنده است و نتیجه‌ها
برای پرس‌وجوهای تکراری کوتاه‌مدت کش می‌شوند.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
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


_LEADING_FILLER = re.compile(
    r"^(?:تازه\u200c?ترین|جدید\u200c?ترین|آخرین|مهم\u200c?ترین|بهترین|برترین)\s+"
)


def _clean_query(query: str) -> str:
    """حذف دستورهای محاوره‌ای از پرس‌وجو تا موتور جستجو نتیجهٔ مرتبط بدهد."""
    q = " ".join((query or "").split())
    if not q:
        return q
    q = re.sub(r"\([^)]*\)", " ", q)
    q = re.split(r"[؛?!؟.\n]", q, maxsplit=1)[0]
    if " را " in q:
        head, tail = q.split(" را ", 1)
        if re.match(
            r"^(?:با|در|بگو|بنویس|خلاصه|بیاور|بده|فهرست|توضیح|جدا|چند)",
            tail.strip(),
        ):
            q = head
    q = re.sub(r"\s+(?:چقدر\s+است|چیست|چه\s+خبر)\s*$", "", q)
    q = q.replace("،", " ").replace(",", " ")
    q = q.strip(" .،,;؛:!?؟")
    return " ".join(q.split())


def _broaden_query(query: str) -> str:
    q = _LEADING_FILLER.sub("", query).strip()
    if " و " in q:
        head, _ = q.rsplit(" و ", 1)
        if len(head.split()) >= 2:
            q = head
    return q.strip(" .،,;؛:!?؟")


def _search_queries(query: str) -> list[str]:
    """۱ تا ۳ نسخهٔ پرس‌وجو: پاک‌شده، گسترده‌تر (بدون صفت/عطف) و متن خام."""
    raw = " ".join((query or "").split())
    cleaned = _clean_query(raw) or raw
    candidates: list[str] = []

    def add(value: str) -> None:
        value = " ".join((value or "").split()).strip(" .،,;؛:!?؟")
        if value and all(value.lower() != c.lower() for c in candidates):
            candidates.append(value)

    add(cleaned)
    add(_broaden_query(cleaned))
    if len(raw) <= 40:
        add(raw)
    return candidates[:3]


_QUERY_STOPWORDS = {
    "و", "در", "از", "به", "با", "را", "برای", "که", "این", "آن", "یک",
    "های", "ها", "است", "هست", "چیست", "بگو", "بنویس", "کن", "بده", "منبع", "لینک",
    "امروز", "فردا", "دیروز", "الان", "اکنون", "لحظه‌ای", "لحظه", "روز",
    "هفته", "ماه", "سال", "ساعت", "اخبار", "خبر", "آخرین", "جدید", "تازه",
    "جدیدترین", "تازه‌ترین", "مهم‌ترین", "بهترین", "ترین",
}


def _query_keywords(query: str) -> list[str]:
    parts = re.split(r"[\s\u200c،,.;:!?؟()\-]+", (query or "").lower())
    return [p for p in parts if len(p) >= 3 and p not in _QUERY_STOPWORDS]


async def _gnews(query: str, max_results: int) -> str:
    """خور RSS خبری Google News؛ سریع و پایدار برای موضوع‌های خبری/روزمره."""
    params = {"q": query, "hl": "fa", "gl": "IR", "ceid": "IR:fa"}
    async with httpx.AsyncClient(timeout=8, headers=_UA, follow_redirects=True) as client:
        resp = await client.get("https://news.google.com/rss/search", params=params)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
    keywords = _query_keywords(query)
    items: list[dict] = []
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", " ", node.findtext("description") or "")
        desc = re.sub(r"\s+", " ", desc).strip()
        if not (title and link):
            continue
        if keywords:
            haystack = f"{title} {desc}".lower()
            matched = sum(1 for word in keywords if word in haystack)
            if matched < min(2, len(keywords)):
                continue
        items.append({"title": title, "url": link, "content": desc})
        if len(items) >= max_results:
            break
    if not items:
        raise ValueError("google news rss returned no relevant items")
    return _format(items)


async def _race_search(stages) -> str:
    """همهٔ مراحل جستجو را هم‌زمان اجرا می‌کند؛ اولین نتیجهٔ غیرخالی برنده است."""
    tasks: dict[asyncio.Task, str] = {}
    for name, run in stages:
        task = asyncio.create_task(run())
        tasks[task] = name
    pending = set(tasks)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                name = tasks[task]
                try:
                    out = task.result()
                except Exception as exc:
                    logger.warning("search stage %s failed: %s", name, exc)
                    continue
                if out and out != "نتیجه‌ای یافت نشد.":
                    return out
                logger.warning("search stage %s returned no results", name)
        return _UNAVAILABLE
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def web_search_tool(settings: ToolSettings, client_factory=httpx.AsyncClient) -> BaseTool:
    cache: dict[str, tuple[float, str]] = {}
    cache_ttl = 120.0

    @tool
    async def web_search(query: str, max_results: int = 5) -> str:
        """جستجوی اینترنت برای اطلاعات به‌روز (خبر، قیمت، رویداد، منابع). خروجی شامل عنوان، لینک و خلاصهٔ هر نتیجه است."""
        max_results = max(1, min(max_results, 3))
        cache_key = f"{' '.join((query or '').lower().split())}|{max_results}"
        cached = cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < cache_ttl:
            return cached[1]

        async def _remember(out: str) -> str:
            if out and out != _UNAVAILABLE:
                if len(cache) >= 64:
                    cache.clear()
                cache[cache_key] = (time.monotonic(), out)
            return out

        api_key = settings.tavily_api_key
        if api_key:
            try:
                out = await _tavily(query, max_results, api_key, client_factory)
                if out and out != "نتیجه‌ای یافت نشد.":
                    return await _remember(out)
            except Exception as exc:
                logger.warning("Tavily failed, falling back to DuckDuckGo: %s", exc)
        queries = _search_queries(query) or [query]
        primary = queries[0]
        stages = []
        for idx, candidate in enumerate(queries):
            stages.append(
                (
                    f"ddg-lite[{idx}]",
                    lambda q=candidate: asyncio.wait_for(_ddg_lite(q, max_results), timeout=8),
                )
            )
            stages.append(
                (
                    f"google-news[{idx}]",
                    lambda q=candidate: asyncio.wait_for(_gnews(q, max_results), timeout=8),
                )
            )
        stages.append(("ddgs", lambda: _ddg(primary, max_results, timeout=7)))
        stages.append(("ddg-instant", lambda: asyncio.wait_for(_ddg_instant(primary, max_results), timeout=5)))
        return await _remember(await _race_search(stages))

    return web_search
