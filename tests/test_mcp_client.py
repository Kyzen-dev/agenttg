from agenttg.mcp_client import load_mcp_tools


async def test_empty_config_returns_empty():
    assert await load_mcp_tools({}) == []


async def test_bad_server_is_skipped_without_crash():
    bad = {"nonexistent": {"command": "definitely-not-a-real-command-xyz", "args": []}}
    tools = await load_mcp_tools(bad)
    assert tools == []
