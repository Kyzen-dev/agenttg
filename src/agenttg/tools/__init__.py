"""Core built-in tools package."""
from __future__ import annotations

from langchain_core.tools import BaseTool

from agenttg.config import Settings
from agenttg.tools.datetime_tool import current_datetime_tool
from agenttg.tools.document_tools import document_tools
from agenttg.tools.fetch_url import fetch_url_tool
from agenttg.tools.memory_tools import memory_tools
from agenttg.tools.reminder_tools import reminder_tools
from agenttg.tools.web_search import web_search_tool


def build_core_tools(settings: Settings, reminder_store=None, doc_store=None) -> list[BaseTool]:
    return [
        current_datetime_tool(),
        web_search_tool(settings.tools),
        fetch_url_tool(),
        *memory_tools(),
        *reminder_tools(),
        *document_tools(),
    ]
