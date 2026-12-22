"""Fetch a URL safely: SSRF egress policy, redirect revalidation, byte-capped read."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from html import unescape
from urllib.parse import urljoin, urlparse

import httpx
from langchain_core.tools import BaseTool, tool

logger = logging.getLogger(__name__)

MAX_CHARS = 8000
MAX_BYTES = 2_000_000
_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}
_FAIL = "🔗 صفحه باز نشد: {reason}. لطفاً لینک را بررسی کنید."


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    text = unescape(html)
    return re.sub(r"\s+", " ", text).strip()


def _ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_global is False  # شامل CGNAT 100.64/10، unnamed، reserved
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _default_resolver(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443)]


async def validate_url(url: str, resolver=_default_resolver) -> None:
    """فقط http(s) و فقط مقصدهای عمومی؛ هر IP خصوصی/لوکال مسدود است (ضد SSRF)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("آدرس نامعتبر")
    if parsed.username or parsed.password:
        raise ValueError("آدرس با اعتبارنامه پذیرفته نمی‌شود")
    host = parsed.hostname
    if not host:
        raise ValueError("آدرس نامعتبر")
    # فقط نام دامنهٔ استاندارد یا IP صریحِ کامل؛ فرم‌های کوتاه/اعشاری/هگز رد می‌شوند
    # (مثل 127.1 یا 2130706433 که سیستم‌عامل‌ها آن‌ها را به loopback حل می‌کنند)
    is_dotted_quad = re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host) is not None
    if re.fullmatch(r"[0-9a-fA-F:.]+", host) and not is_dotted_quad:
        ip_obj = ipaddress.ip_address(host)  # IPv6 یا IPv4 کامل
        if _ip_blocked(ip_obj):
            raise ValueError("مقصد غیرمجاز (آدرس خصوصی)")
        return
    if is_dotted_quad:
        if _ip_blocked(ipaddress.ip_address(host)):
            raise ValueError("مقصد غیرمجاز (آدرس خصوصی)")
        return
    if not re.fullmatch(r"[A-Za-z0-9.\-\u00A1-\uFFFF]+", host) or "." not in host:
        raise ValueError("نام میزبان نامعتبر")
    for ip_str in await asyncio.to_thread(resolver, host):
        if _ip_blocked(ipaddress.ip_address(ip_str)):
            raise ValueError("مقصد غیرمجاز (آدرس خصوصی)")


def fetch_url_tool(client_factory=httpx.AsyncClient, resolver=_default_resolver) -> BaseTool:
    @tool
    async def fetch_url(url: str) -> str:
        """محتوای متنی یک صفحهٔ وب را می‌خواند. برای خواندن لینک‌هایی که کاربر می‌فرستد یا نتایج جستجو استفاده کن."""
        current = url
        try:
            async with client_factory(timeout=15, headers=_UA, follow_redirects=False) as client:
                for _ in range(4):
                    await validate_url(current, resolver)
                    async with client.stream("GET", current) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            location = resp.headers.get("location")
                            if not location:
                                return _FAIL.format(reason="ریدایرکت نامعتبر")
                            current = urljoin(current, location)
                            continue
                        resp.raise_for_status()
                        data = b""
                        async for chunk in resp.aiter_bytes():
                            data += chunk
                            if len(data) >= MAX_BYTES:
                                break
                        html = data.decode(resp.encoding or "utf-8", errors="replace")
                        break
                else:
                    return _FAIL.format(reason="تعداد ریدایرکت بیش از حد")
        except ValueError as exc:
            return _FAIL.format(reason=str(exc))
        except Exception as exc:
            logger.warning("fetch_url failed for %s: %s", url, exc)
            return _FAIL.format(reason=type(exc).__name__)
        text = html_to_text(html)
        if not text:
            return "🔗 صفحه متن قابل خواندنی نداشت."
        if len(text) > MAX_CHARS:
            return text[:MAX_CHARS] + " …[ادامه دارد]"
        return text

    return fetch_url
