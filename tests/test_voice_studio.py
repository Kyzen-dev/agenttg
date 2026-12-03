from agenttg.telegram.voice_studio_handlers import (
    on_voice_studio_generate,
    on_voice_studio_set,
    on_voice_studio_stt,
    voice_studio_keyboard,
    voice_studio_state,
    voice_studio_text,
)
from tests.test_telegram_handlers import FakeBot, make_deps


def test_voice_studio_state_and_text():
    deps = make_deps(None)
    state = voice_studio_state(deps, 111)
    assert state["model"] == "mini" and state["voice"] == "parisa.wav"
    text = voice_studio_text({"voice_studio": state})
    assert "MINI" in text and "پریسا" in text


def test_voice_studio_keyboard_has_all_actions():
    deps = make_deps(None)
    kb = voice_studio_keyboard(voice_studio_state(deps, 111))
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("ویس" in t for t in labels)
    assert any("متن" in t for t in labels)
    assert any("تاریخ" in t for t in labels)
    assert any("بازگشت" in t for t in labels)


async def test_voice_studio_set_cycles_and_isolated(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_voice_studio_set(deps, 111, "model", bot)
    assert deps.user_state[111]["voice_studio"]["model"] == "lite"
    await on_voice_studio_set(deps, 111, "voice", bot)
    assert deps.user_state[111]["voice_studio"]["voice"] == "voice1.wav"
    assert "voice_studio" not in deps.user_state.get(222, {})


async def test_voice_studio_generate_and_stt_set_pending(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_voice_studio_generate(deps, 111, bot)
    assert deps.user_state[111]["awaiting_tts"] is True
    assert deps.user_state[111]["tts_text_pending"] is True
    await on_voice_studio_stt(deps, 111, bot)
    assert deps.user_state[111]["awaiting_stt_text"] is True
