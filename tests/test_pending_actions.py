from agenttg.telegram.image_handlers import on_pending_image
from agenttg.telegram.tts_handlers import on_pending_tts
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_pending_tts_text_converts_without_graph(settings, monkeypatch):
    class FakeCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            assert text == "سلام"
            return b"RIFF"

    monkeypatch.setattr("agenttg.telegram.tts_handlers.CillaVoiceClient", FakeCilla)
    monkeypatch.setattr("agenttg.telegram.tts_handlers.wav_to_ogg", lambda wav: _ogg())
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["awaiting_tts"] = True
    deps.user_state[111]["tts_text"] = "سلام"
    class VoiceBot(FakeBot):
        async def send_voice(self, chat_id, voice, caption=None, **kw):
            self.voice = voice

    vb = VoiceBot()
    assert await on_pending_tts(deps, 111, vb) is True
    assert vb.voice == b"OggS"
    assert "awaiting_tts" not in deps.user_state[111]


async def test_pending_image_text_generates_without_graph(settings, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            assert prompt.startswith("a kite")
            return b"PNG"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["awaiting_image"] = True
    deps.user_state[111]["image_prompt"] = "a kite"
    bot = FakeBot()
    assert await on_pending_image(deps, 111, bot) is True
    assert "awaiting_image" not in deps.user_state[111]


async def _ogg():
    return b"OggS"
