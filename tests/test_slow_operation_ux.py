from agenttg.telegram.image_handlers import on_image, on_image_edit
from agenttg.telegram.tts_handlers import on_tts
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_tts_shows_progress_and_done(settings, monkeypatch):
    class FakeCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="mini", voice="parisa.wav"):
            return b"RIFF"

    monkeypatch.setattr("agenttg.telegram.tts_handlers.CillaVoiceClient", FakeCilla)
    async def fake_ogg(w):
        return b"OGG"

    monkeypatch.setattr("agenttg.telegram.tts_handlers.wav_to_ogg", fake_ogg)
    deps = make_deps(settings)
    bot = FakeBot()
    await on_tts(deps, 111, 111, "سلام", "mini", "parisa.wav", bot)
    assert any("🎙" in t for _, t, _ in bot.sent)
    assert any("انجام شد" in t for t, _ in bot.edits)


async def test_image_shows_progress_and_done(settings, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512", n=1):
            return [b"PNG"]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    bot.photos = []
    await on_image(deps, 111, 111, "گربه", bot, engineer=False)
    assert any("🎬" in t for _, t, _ in bot.sent)
    assert any("انجام شد" in t for t, _ in bot.edits)
    assert len(bot.photos) == 1


async def test_image_edit_shows_progress_and_done(settings, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def edit(self, image, prompt, model="gpt-image-2.5", size="512x512", n=1):
            return [b"EDITED"]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    bot.photos = []
    await on_image_edit(deps, 111, 111, b"PNG", "نئون", bot)
    assert any("🖼" in t for _, t, _ in bot.sent)
    assert any("انجام شد" in t for t, _ in bot.edits)
