"""Personal-account MCP tools are curated and namespaced (owner-only)."""
from types import SimpleNamespace

from agenttg.mcp_client import PERSONAL_TOOL_PREFIX, select_personal_tools


def _tool(name):
    return SimpleNamespace(name=name, metadata=None)


def test_only_allowlisted_tools_survive():
    tools = [_tool("get_chats"), _tool("search_messages"), _tool("send_message"), _tool("reply_to_message"), _tool("ban_user")]
    selected = select_personal_tools(tools)
    assert [t.name for t in selected] == [
        f"{PERSONAL_TOOL_PREFIX}get_chats",
        f"{PERSONAL_TOOL_PREFIX}search_messages",
    ]


def test_selection_is_empty_for_unknown_names():
    assert select_personal_tools([_tool("nope")]) == []
