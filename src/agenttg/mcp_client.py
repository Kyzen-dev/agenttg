"""MCP client: config-driven dynamic tools with per-server fault isolation."""
from __future__ import annotations

import logging

from langchain.mcp import MCPAdapter
from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


async def load_mcp_tools(mcp_servers: dict) -> list[BaseTool]:
    """بارگذاری ابزارها از سرورهای MCP پیکربندی‌شده؛ شکست یک سرور بقیه را نمی‌برد."""
    if not mcp_servers:
        return []
    tools: list[BaseTool] = []
    for name, connection in mcp_servers.items():
        try:
            async with MCPAdapter({"mcpServers": {name: connection}}) as adapter:
                server_tools = await adapter.list_tools()
                tools.extend(server_tools)
                logger.info("MCP server %s: %d tools loaded", name, len(server_tools))
        except Exception as exc:
            logger.warning("MCP server %s failed to load (skipped): %s", name, exc)
    return tools
