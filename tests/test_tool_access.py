"""Owner-only gate for personal-account MCP tools (telegram-mcp)."""
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from agenttg.agent import ToolAccessMiddleware


def _request(name: str, user_id: int, call_id: str = "call-1"):
    return SimpleNamespace(
        tool_call={"name": name, "args": {}, "id": call_id},
        runtime=SimpleNamespace(context={"user_id": user_id}),
    )


async def test_non_admin_cannot_call_protected_tool():
    middleware = ToolAccessMiddleware({111}, {"send_message", "read_chat_history"})
    called = False

    async def handler(request):
        nonlocal called
        called = True
        return "ok"

    result = await middleware.awrap_tool_call(_request("send_message", 222), handler)
    assert called is False
    assert isinstance(result, ToolMessage)
    assert "مالک" in result.content
    assert result.tool_call_id == "call-1"


async def test_admin_can_call_protected_tool():
    middleware = ToolAccessMiddleware({111}, {"send_message"})

    async def handler(request):
        return "ok"

    result = await middleware.awrap_tool_call(_request("send_message", 111), handler)
    assert result == "ok"


async def test_unprotected_tool_is_open_to_everyone():
    middleware = ToolAccessMiddleware({111}, {"send_message"})

    async def handler(request):
        return "ok"

    result = await middleware.awrap_tool_call(_request("web_search", 222), handler)
    assert result == "ok"
