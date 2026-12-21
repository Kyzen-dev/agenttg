"""MCP client: config-driven dynamic tools with per-server fault isolation."""
from __future__ import annotations

import asyncio
import inspect
import logging
import os

from langchain.mcp import MCPAdapter
from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOOLS_PER_SERVER = 40
DEFAULT_TOOL_TIMEOUT = 30.0
DEFAULT_MAX_RESULT_CHARS = 8000

# Personal-account MCP server (telegram-mcp) is owner-only and exposes a small,
# curated surface: reads + reply/send. Destructive, admin and secret-chat tools
# stay hidden, and every name is namespaced to avoid collisions.
PERSONAL_SERVERS = {"telegram-mcp"}
PERSONAL_TOOL_PREFIX = "personal_"
PERSONAL_TOOL_ALLOWLIST = {
    "get_chats",
    "get_chat",
    "get_full_chat",
    "get_full_user",
    "get_history",
    "get_messages",
    "get_pinned_messages",
    "get_message_context",
    "search_messages",
    "search_global",
    "search_contacts",
}


def select_personal_tools(tools):
    """Keep only the safe subset and namespace it so it cannot collide."""
    selected = []
    for tool in tools:
        if tool.name in PERSONAL_TOOL_ALLOWLIST:
            tool.name = f"{PERSONAL_TOOL_PREFIX}{tool.name}"
            selected.append(tool)
    return selected


def _connection_with_env(connection: dict) -> dict:
    """محیط پروسهٔ اصلی (توکن‌ها و …) را به پروسهٔ فرعی stdio پاس بده.

    آداپتور MCP به‌صورت پیش‌فرض فقط یک محیط حداقلی می‌فرستد و سرورهایی مثل
    telegram-actions که configشان به ${BOT_TOKEN} نیاز دارد بالا نمی‌آیند.
    مقادیر صریحِ env در config سرور (اگر باشد) بر محیط ارثی مقدم است.
    """
    conn = dict(connection)
    if conn.get("url"):
        return conn  # سرور HTTP راه دور؛ env پروسه لازم نیست
    inherited = conn.get("env") or {}
    conn["env"] = {**os.environ, **{str(k): str(v) for k, v in inherited.items()}}
    return conn


async def _list_server_tools(name: str, connection: dict):
    async with MCPAdapter({"mcpServers": {name: connection}}) as adapter:
        return await adapter.list_tools()


def _wrap_mcp_tool(tool, *, timeout: float, max_chars: int):
    """Apply per-call timeout and result truncation to an MCP tool."""
    original = getattr(tool, "coroutine", None)
    if original is None:
        return tool

    async def wrapped(*args, **kwargs):
        try:
            result = await asyncio.wait_for(original(*args, **kwargs), timeout=timeout)
        except TimeoutError:
            return f"⏱ ابزار {tool.name} بیش از {int(timeout)} ثانیه طول کشید و متوقف شد."
        except Exception as exc:
            return f"⚠️ ابزار {tool.name} با خطا مواجه شد ({type(exc).__name__})."
        if isinstance(result, str) and len(result) > max_chars:
            return result[:max_chars] + " …[ادامه دارد]"
        return result

    try:
        wrapped.__signature__ = inspect.signature(original)
    except (TypeError, ValueError):
        pass
    try:
        tool.coroutine = wrapped
    except Exception:
        try:
            tool = tool.model_copy(update={"coroutine": wrapped})
        except Exception:
            pass
    return tool


async def load_mcp_tools(
    mcp_servers: dict,
    *,
    max_tools_per_server: int = DEFAULT_MAX_TOOLS_PER_SERVER,
    tool_timeout: float = DEFAULT_TOOL_TIMEOUT,
    max_result_chars: int = DEFAULT_MAX_RESULT_CHARS,
) -> list[BaseTool]:
    """بارگذاری ابزارها از سرورهای MCP پیکربندی‌شده؛ شکست یک سرور بقیه را نمی‌برد."""
    if not mcp_servers:
        return []
    tools: list[BaseTool] = []
    for name, connection in mcp_servers.items():
        try:
            server_tools = await asyncio.wait_for(
                _list_server_tools(name, _connection_with_env(connection)), timeout=25
            )
        except Exception as exc:
            logger.warning("MCP server %s failed to load (skipped): %s", name, exc)
            continue
        if name in PERSONAL_SERVERS:
            server_tools = select_personal_tools(server_tools)
        if len(server_tools) > max_tools_per_server:
            logger.warning(
                "MCP server %s exposes %d tools; capping at %d",
                name, len(server_tools), max_tools_per_server,
            )
            server_tools = server_tools[:max_tools_per_server]
        for tool in server_tools:
            tool = _wrap_mcp_tool(tool, timeout=tool_timeout, max_chars=max_result_chars)
            tool.metadata = {**(tool.metadata or {}), "mcp_server": name}
            tools.append(tool)
        logger.info("MCP server %s: %d tools loaded", name, len(server_tools))
    return tools
