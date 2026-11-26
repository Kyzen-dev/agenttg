
import pytest

from agenttg.telegram import voice_handlers as vh
from agenttg.voice.cilla import VoiceUnavailableError
from tests.test_telegram_handlers import FakeBot, make_deps


class VoiceFakeBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.voices = []
        self.audios = []
        self.actions = []

    async def send_voice(self, chat_id, voice, caption=None, **kw):
        self.voices.append((voice, caption))

    async def send_audio(self, chat_id, audio, caption=None, **kw):
        self.audios.append((audio, caption))

    async def send_chat_action(self, chat_id, action, **kw):
        self.actions.append(action)


class FakeCilla:
    def __init__(self, base_url, **kw):
        self.base_url = base_url

    async def transcribe(self, path):
        return "سلام دستیار امروز چه خبر؟"

    async def synthesize(self, text, model="lite", voice="parisa.wav"):
        return b"RIFF-wav"


@pytest.fixture
def cilla_mock(monkeypatch):
    monkeypatch.setattr(vh, "CillaVoiceClient", FakeCilla)
    monkeypatch.setattr(vh, "wav_to_ogg", lambda wav: _async(b"OggS"))


async def _async(x):
    return x


async def test_auto_mode_replies_with_voice(settings, cilla_mock):
    bot = VoiceFakeBot()
    deps = make_deps(settings)
    deps.user_state[111] = {"voice_mode": "auto"}
    await vh.on_voice(deps, 1, 111, "voice.ogg", bot)
    texts = [t for _, t, _ in bot.sent]
    assert any("🎙 متن پیام شما" in t for t in texts)
    assert len(bot.voices) == 1
    assert bot.voices[0][0] == b"OggS"


async def test_off_mode_no_voice_reply(settings, cilla_mock):
    bot = VoiceFakeBot()
    deps = make_deps(settings)
    deps.user_state[111] = {"voice_mode": "off"}
    await vh.on_voice(deps, 1, 111, "voice.ogg", bot)
    assert bot.voices == []


async def test_on_mode_always_voice(settings, cilla_mock):
    bot = VoiceFakeBot()
    deps = make_deps(settings)
    deps.user_state[111] = {"voice_mode": "on"}
    await vh.on_voice(deps, 1, 111, "voice.ogg", bot)
    assert len(bot.voices) == 1


async def test_cilla_down_returns_persian_message(settings, monkeypatch):
    class DownCilla(FakeCilla):
        async def transcribe(self, path):
            raise VoiceUnavailableError("connection refused")

    monkeypatch.setattr(vh, "CillaVoiceClient", DownCilla)
    bot = VoiceFakeBot()
    deps = make_deps(settings)
    await vh.on_voice(deps, 1, 111, "voice.ogg", bot)
    assert any("🎙" in t and "در دسترس نیست" in t for _, t, _ in bot.sent)
    assert deps.graph.calls == []


async def test_empty_transcript(settings, monkeypatch):
    class EmptyCilla(FakeCilla):
        async def transcribe(self, path):
            return "   "

    monkeypatch.setattr(vh, "CillaVoiceClient", EmptyCilla)
    bot = VoiceFakeBot()
    deps = make_deps(settings)
    await vh.on_voice(deps, 1, 111, "voice.ogg", bot)
    assert any("قابل تشخیص نبود" in t for _, t, _ in bot.sent)
    assert deps.graph.calls == []
