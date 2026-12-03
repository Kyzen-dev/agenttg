from agenttg.telegram.image_handlers import on_image_edit, on_image_edit_request
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_image_edit_request_sets_pending(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image_edit_request(deps, 111, bot)
    assert deps.user_state[111]["awaiting_image_edit"] is True


async def test_image_edit_sends_result(settings, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def edit(self, image, prompt, model="gpt-image-2.5", size="512x512", n=1):
            assert image == b"PNGDATA"
            assert "نئون" in prompt
            return [b"EDITED"]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    bot.photos = []
    await on_image_edit(deps, 111, 111, b"PNGDATA", "تبدیل به نئون", bot)
    assert len(bot.photos) == 1
    assert "ویرایش" in (bot.photos[0][2] or "")
