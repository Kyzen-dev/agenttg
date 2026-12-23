
from agenttg.telegram.image_handlers import on_image, send_image_asset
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
    assert any("🎬" in (caption or "") for _, _, caption in bot.photos)


async def test_image_command_missing_text(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "", bot)
    assert any("🎬" in t for _, t, _ in bot.sent)


async def test_send_image_asset_reads_gallery_file(settings, tmp_path):
    path = tmp_path / "pic.png"
    path.write_bytes(b"PNGDATA")

    class Assets:
        async def get(self, user_id, asset_id):
            assert (user_id, asset_id) == (111, "a1")
            return {"path": str(path), "prompt": "گربهٔ نارنجی"}

    deps = make_deps(settings)
    deps.image_assets = Assets()
    bot = FakeBot()
    bot.photos = []
    ok = await send_image_asset(deps, 111, 111, "a1", bot)
    assert ok is True
    assert len(bot.photos) == 1
