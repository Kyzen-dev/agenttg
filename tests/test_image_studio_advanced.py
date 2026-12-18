from agenttg.telegram.image_handlers import istudio_keyboard, istudio_text, on_image, on_istudio_set


async def test_image_client_n_and_multi_photo(settings, monkeypatch):
    calls = {}

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512", n=1):
            calls["n"] = n
            calls["size"] = size
            return [b"PNG1", b"PNG2"]

    class FakeEngineer:
        async def __call__(self, *a, **k):
            return "engineered prompt"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    monkeypatch.setattr("agenttg.telegram.image_handlers.engineer_image_prompt", FakeEngineer())
    deps = __import__("tests.test_telegram_handlers", fromlist=["make_deps"]).make_deps(settings)
    bot = __import__("tests.test_telegram_handlers", fromlist=["FakeBot"]).FakeBot()
    bot.photos = []
    await on_image(deps, 111, 111, "گربه", bot, genre="cinematic", light="golden", aspect="16:9", n=2)
    assert calls["n"] == 2 and calls["size"] == "1536x1024"
    assert len(bot.photos) == 2


def test_istudio_keyboard_and_prefs(settings):
    from tests.test_telegram_handlers import make_deps

    deps = make_deps(settings)
    state = deps.user_state.setdefault(111, {}).setdefault("image_studio", {"genre": "cinematic", "light": "golden", "aspect": "1:1", "n": 1})
    kb = istudio_keyboard(state)
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("ژانر" in t for t in labels)
    assert any("تعداد" in t for t in labels)
    assert "سینمایی" in istudio_text(state)


async def test_istudio_set_cycles_n(settings):
    from tests.test_telegram_handlers import FakeBot, make_deps

    deps = make_deps(settings)
    bot = FakeBot()
    state = deps.user_state.setdefault(111, {}).setdefault("image_studio", {"genre": "cinematic", "light": "golden", "aspect": "1:1", "n": 1})
    await on_istudio_set(deps, 111, "n", bot)
    assert state["n"] == 2
