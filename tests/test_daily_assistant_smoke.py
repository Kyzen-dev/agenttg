from telegram.ext import CommandHandler, InlineQueryHandler

from agenttg.main import build_deps
from agenttg.telegram.app import build_application
from agenttg.telegram.reminder_handlers import on_reminders


async def test_daily_assistant_wiring(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    settings.db.sqlite_path = tmp_path / "core.db"
    deps = await build_deps(settings)
    assert deps.reminders is not None
    app = build_application(settings, deps)
    group0 = app.handlers[0]
    commands = [h for h in group0 if isinstance(h, CommandHandler)]
    names = {c for handler in commands for c in handler.commands}
    assert "reminders" in names
    assert "briefing" in names
    assert "tts" in names
    assert any(isinstance(h, InlineQueryHandler) for h in group0)
    text, _ = await on_reminders(deps, 111, None)
    assert "نداری" in text
