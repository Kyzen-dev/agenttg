from agenttg.telegram.image_handlers import on_studio_generate
from agenttg.telegram.voice_studio_handlers import on_voice_studio_generate
from tests.test_telegram_handlers import FakeBot, make_deps


def test_generate_handlers_clear_the_other_pending_flag():
    deps = make_deps(None)
    bot = FakeBot()

    import asyncio

    asyncio.run(on_voice_studio_generate(deps, 111, bot))
    state = deps.user_state[111]
    assert state["awaiting_tts"] is True
    assert "awaiting_image" not in state

    asyncio.run(on_studio_generate(deps, 111, bot))
    state = deps.user_state[111]
    assert state["awaiting_image"] is True
    assert "awaiting_tts" not in state
