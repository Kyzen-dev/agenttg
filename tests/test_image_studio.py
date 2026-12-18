from agenttg.telegram.image_handlers import (
    on_image,
    on_pending_image,
    on_studio_generate,
    on_studio_set,
    studio_keyboard,
    studio_text,
)
from tests.test_telegram_handlers import FakeBot, make_deps


def test_studio_keyboard_and_text():
    state = {"studio": {"genre": "cinematic", "light": "golden", "aspect": "1:1"}}
    kb = studio_keyboard(state)
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("سینمایی" in t for t in labels)
    assert any("بساز" in t for t in labels)
    text = studio_text(state)
    assert "سینمایی" in text and "طلا" in text and "1:1" in text


async def test_studio_set_updates_state(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_studio_set(deps, 111, "genre", "anime", bot)
    assert deps.user_state[111]["studio"]["genre"] == "anime"


async def test_studio_generate_sets_pending(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_studio_generate(deps, 111, bot)
    assert deps.user_state[111]["awaiting_image"] is True


async def test_image_uses_enhanced_prompt_and_size(settings, monkeypatch):
    captured = {}

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            captured["prompt"] = prompt
            captured["size"] = size
            return b"PNG"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "ttehران", bot, genre="cinematic", light="golden", aspect="16:9")
    assert "sينم" not in captured["prompt"]  # فارسی保持
    assert "سینمایی" in captured["prompt"]
    assert "نور طلایی" in captured["prompt"]
    assert captured["size"] == "1536x1024"


async def test_pending_image_uses_studio_prefs(settings, monkeypatch):
    captured = {}

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            captured["prompt"] = prompt
            captured["size"] = size
            return b"PNG"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    state = deps.user_state.setdefault(111, {})
    state["awaiting_image"] = True
    state["image_prompt"] = " شهر تهران"
    state["studio"] = {"genre": "product", "light": "neon", "aspect": "9:16"}
    bot = FakeBot()
    assert await on_pending_image(deps, 111, bot) is True
    assert "محصول" in captured["prompt"]
    assert "نئون" in captured["prompt"]
    assert captured["size"] == "1024x1536"
