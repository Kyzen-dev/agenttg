"""Core built-in tools package."""
from __future__ import annotations

from langchain_core.tools import BaseTool

from agenttg.config import Settings
from agenttg.tools.datetime_tool import current_datetime_tool
from agenttg.tools.document_tools import document_tools
from agenttg.tools.fetch_url import fetch_url_tool
from agenttg.tools.image_tools import image_tools
from agenttg.tools.memory_tools import memory_tools
from agenttg.tools.python_sandbox import python_tools
from agenttg.tools.reminder_tools import reminder_tools
from agenttg.tools.web_search import web_search_tool
from agenttg.tools.youtube import youtube_tools


def build_core_tools(
    settings: Settings,
    reminder_store=None,
    doc_store=None,
    *,
    utility_model=None,
    youtube_summarizer=None,
    image_client_factory=None,
) -> list[BaseTool]:
    image_kwargs = {"client_factory": image_client_factory} if image_client_factory is not None else {}
    return [
        current_datetime_tool(),
        web_search_tool(settings.tools),
        fetch_url_tool(),
        *memory_tools(),
        *reminder_tools(),
        *document_tools(),
        *youtube_tools(
            summarizer=youtube_summarizer or utility_model,
            proxy=settings.tools.youtube_proxy_url,
            invidious_instances=settings.tools.youtube_invidious_instances or None,
            use_third_party=settings.tools.youtube_third_party_fallback,
        ),
        *python_tools(),
        *image_tools(settings, **image_kwargs),
    ]
