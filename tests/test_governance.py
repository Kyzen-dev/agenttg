"""Governance: MCP tool caps/timeouts/truncation, config sections, presets."""
from pathlib import Path

from langchain_core.tools import StructuredTool

from agenttg import mcp_client
from agenttg.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def _tool(name: str, result: str = "ok", delay: float = 0.0):
    async def _impl(x: str = "") -> str:
        if delay:
            import asyncio

            await asyncio.sleep(delay)
        return result

    return StructuredTool.from_function(coroutine=_impl, name=name, description="fake tool")


async def test_mcp_caps_tools_per_server(monkeypatch):
    async def fake_list(name, connection):
        return [_tool(f"t{i}") for i in range(5)]

    monkeypatch.setattr(mcp_client, "_list_server_tools", fake_list)
    tools = await mcp_client.load_mcp_tools({"srv": {"command": "x"}}, max_tools_per_server=3)
    assert len(tools) == 3
    assert all(t.metadata["mcp_server"] == "srv" for t in tools)


async def test_mcp_truncates_and_times_out_tool_results(monkeypatch):
    async def fake_list(name, connection):
        return [
            _tool("big", result="a" * 200),
            _tool("slow", result="late", delay=0.5),
        ]

    monkeypatch.setattr(mcp_client, "_list_server_tools", fake_list)
    tools = await mcp_client.load_mcp_tools(
        {"srv": {"command": "x"}}, tool_timeout=0.05, max_result_chars=50
    )
    by_name = {t.name: t for t in tools}
    big = await by_name["big"].ainvoke({"x": "hi"})
    assert len(big) < 200
    assert "ادامه دارد" in big
    slow = await by_name["slow"].ainvoke({"x": "hi"})
    assert "⏱" in slow


def test_config_has_telegram_actions_and_dev_tunnel(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:A")
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        'bot:\n  token: "${BOT_TOKEN}"\n  stream_draft: true\n'
        "models:\n  main: openai:gpt-4o-mini\n  utility: openai:gpt-4o-mini\n"
        "  pricing_currency: IRT\n  pricing:\n    gpt-4o-mini: [50698, 202791]\n"
        "telegram_actions:\n  rate_limit_per_minute: 12\n"
        'webapp:\n  enabled: true\n  dev_tunnel: "https://x.trycloudflare.com"\n',
        encoding="utf-8",
    )
    loaded = load_settings(cfg)
    assert loaded.telegram_actions.rate_limit_per_minute == 12
    assert loaded.webapp.dev_tunnel == "https://x.trycloudflare.com"
    assert loaded.bot.stream_draft is True
    assert loaded.models.pricing_currency == "IRT"
    assert loaded.models.pricing["gpt-4o-mini"] == [50698, 202791]


def test_config_defaults_for_new_sections(settings):
    assert settings.telegram_actions.rate_limit_per_minute == 30
    assert settings.webapp.dev_tunnel is None
    assert settings.bot.stream_draft is False
    assert settings.models.pricing_currency == "USD"
    assert settings.models.image_edit_style == "edits"
    assert settings.models.image_api_key_env == "ONEXAI_API_KEY"
    assert settings.models.vision_model is None


def test_gdrive_preset_exists():
    preset = ROOT / "presets" / "gdrive.yaml"
    assert preset.exists()
    text = preset.read_text(encoding="utf-8")
    assert "gdrive" in text and "${GDRIVE_CREDENTIALS_PATH}" in text
