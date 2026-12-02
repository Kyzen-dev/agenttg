from fastapi.testclient import TestClient

from agenttg.telegram.image_handlers import on_image
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_image_command_success(settings, tmp_path, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            return b"PNG-BYTES"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "a blue kite", bot)
    assert any("🎨" in t for _, t, _ in bot.sent)


async def test_image_command_missing_text(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "", bot)
    assert any("/image" in t for _, t, _ in bot.sent)
