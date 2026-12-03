from telegram.ext import CommandHandler

from agenttg.main import build_deps
from agenttg.telegram.app import build_application


async def test_dual_studios_wiring(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    settings.db.sqlite_path = tmp_path / "core.db"
    deps = await build_deps(settings)
    app = build_application(settings, deps)
    names = {c for h in app.handlers[0] if isinstance(h, CommandHandler) for c in h.commands}
    assert "studio" in names and "voicestudio" in names
    handler_types = [type(h).__name__ for h in app.handlers[0]]
    assert "InlineQueryHandler" in handler_types
    assert handler_types.count("MessageHandler") >= 4

    from agenttg.telegram.image_handlers import istudio_keyboard
    from agenttg.telegram.voice_studio_handlers import voice_studio_keyboard

    assert istudio_keyboard({"genre": "cinematic", "light": "golden", "aspect": "1:1", "n": 1})
    assert voice_studio_keyboard({"model": "mini", "voice": "parisa.wav"})
