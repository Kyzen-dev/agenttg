from agenttg.telegram.handlers import on_memory_text
from agenttg.telegram.tts_handlers import on_tts
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_pending_memory_text_saved_once_and_not_forwarded(settings):
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["awaiting_memory"] = True
    result = await on_memory_text(deps, 111, "من عاشق قهوه‌ام")
    assert result is not None
    assert "✅" in result
    facts = await deps.memory.list_facts(111)
    assert facts[0].text == "من عاشق قهوه‌ام"
    assert "awaiting_memory" not in deps.user_state[111]
    assert await on_memory_text(deps, 111, "سلام عادی") is None


async def test_pending_memory_is_per_user(settings):
    deps = make_deps(settings)
    result = await on_memory_text(deps, 222, "متن دیگری")
    assert result is None


async def test_tts_command_and_model_selection(settings, monkeypatch):
    class FakeCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            assert model == "mini"
            assert voice == "parisa.wav"
            return b"RIFF"

    monkeypatch.setattr("agenttg.telegram.tts_handlers.CillaVoiceClient", FakeCilla)
    monkeypatch.setattr("agenttg.telegram.tts_handlers.wav_to_ogg", lambda wav: _ogg())
    deps = make_deps(settings)
    bot = FakeBot()

    class VoiceBot(FakeBot):
        async def send_voice(self, chat_id, voice, caption=None, **kw):
            self.voice = (voice, caption)

    vb = VoiceBot()
    await on_tts(deps, 111, 111, "سلام تست", "mini", "parisa.wav", vb)
    assert vb.voice[0] == b"OggS"


async def _ogg():
    return b"OggS"


async def test_tts_down_returns_persian_message(settings, monkeypatch):
    from agenttg.voice.cilla import VoiceUnavailableError

    class DownCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            raise VoiceUnavailableError("down")

    monkeypatch.setattr("agenttg.telegram.tts_handlers.CillaVoiceClient", DownCilla)
    deps = make_deps(settings)
    bot = FakeBot()
    await on_tts(deps, 111, 111, "سلام", "mini", "parisa.wav", bot)
    assert any("در دسترس نیست" in t for _, t, _ in bot.sent)
