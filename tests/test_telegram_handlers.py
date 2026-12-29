from types import SimpleNamespace

from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps, thread_id_for
from agenttg.memory import MemoryStore
from agenttg.telegram import handlers as h
from agenttg.telegram.keyboards import memory_keyboard, settings_keyboard, start_keyboard


class FakeBot:
    def __init__(self):
        self.sent = []
        self.edits = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text, reply_markup))
        return SimpleNamespace(message_id=len(self.sent))

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kw):
        self.edits.append((text, reply_markup))
        return SimpleNamespace(message_id=message_id or 1)

    async def send_chat_action(self, chat_id, action, **kw):
        return None

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        self.photos.append((chat_id, photo, caption))

    photos: list = []
    voices: list = []
    audios: list = []

    async def send_voice(self, chat_id, voice, caption=None, **kw):
        self.voices.append((chat_id, voice, caption))

    async def send_audio(self, chat_id, audio, caption=None, **kw):
        self.audios.append((chat_id, audio, caption))


class FakeGraph:
    def __init__(self, tokens=("سلام ", "دنیا"), error=None):
        self._tokens = tokens
        self._error = error
        self.calls = []

    async def astream(self, input, config=None, context=None, stream_mode=None):
        self.calls.append((input, config, context))
        if self._error:
            raise self._error
        for t in self._tokens:
            yield SimpleNamespace(content=t), {"langgraph_node": "model"}


def make_deps(settings, graph=None):
    return Deps(
        settings=settings,
        graph=graph or FakeGraph(),
        memory=MemoryStore(__import__("langgraph.store.memory", fromlist=["InMemoryStore"]).InMemoryStore()),
        checkpointer=None,
        store=None,
    )


async def test_on_text_streams_and_finishes(settings):
    bot = FakeBot()
    deps = make_deps(settings)
    await h.on_text(deps, 1, 111, "سلام", bot)
    assert bot.sent[0][1].startswith("⏳")
    assert bot.edits[-1][0] == "سلام دنیا"
    assert deps.graph.calls[0][1]["configurable"]["thread_id"] == thread_id_for(1)
    assert deps.graph.calls[0][2]["user_id"] == 111


async def test_on_text_error_returns_persian_retry(settings):
    bot = FakeBot()
    deps = make_deps(settings, graph=FakeGraph(error=RuntimeError("all providers down")))
    await h.on_text(deps, 1, 111, "سلام", bot)
    texts = [t for _, t, _ in bot.sent]
    assert any("⚠️" in t for t in texts)
    markup = bot.sent[-1][2]
    assert isinstance(markup, InlineKeyboardMarkup)


async def test_on_text_error_cancels_streamer_and_clears_busy(settings):
    bot = FakeBot()
    deps = make_deps(settings, graph=FakeGraph(error=RuntimeError("all providers down")))
    await h.on_text(deps, 1, 111, "سلام", bot)
    assert any("⛔" in t for t, _ in bot.edits)
    assert any("⚠️" in t for _, t, _ in bot.sent)
    assert "busy" not in deps.user_state[1]


async def test_on_new_starts_fresh_thread(settings):
    deps = make_deps(settings)
    before = h.current_thread(deps, 1)
    text = await h.on_new(deps, 1)
    after = h.current_thread(deps, 1)
    assert before != after
    assert "🆕" in text


async def test_memory_view_and_forget(settings):
    deps = make_deps(settings)
    key = await deps.memory.remember(111, "من قهوه دوست دارم")
    text, markup = await h.on_memory_view(deps, 111)
    assert "من قهوه دوست دارم" in text
    assert isinstance(markup, InlineKeyboardMarkup)
    result = await h.on_forget(deps, key, 111)
    assert "🗑" in result
    assert await deps.memory.list_facts(111) == []


async def test_settings_toggle_voice_mode(settings):
    deps = make_deps(settings)
    assert await h.on_settings_toggle(deps, "auto", 111) is True
    assert deps.user_state[111]["voice_mode"] == "auto"
    assert await h.on_settings_toggle(deps, "invalid", 111) is False


async def test_model_set_admin_only(settings, monkeypatch):
    deps = make_deps(settings)
    denied = await h.on_model_set(deps, "openai:gpt-4o-mini", 222)
    assert "⛔" in denied

    async def fake_build_graph(settings, checkpointer, store):
        return FakeGraph()

    monkeypatch.setattr(h, "build_graph", fake_build_graph)
    ok = await h.on_model_set(deps, "openai:gpt-4o-mini", 111)
    assert "🤖" in ok
    assert deps.settings.models.main == "openai:gpt-4o-mini"


async def test_model_set_invalid_spec_returns_persian_error(settings):
    deps = make_deps(settings)
    result = await h.on_model_set(deps, "not-a-model", 111)
    assert "نامعتبر" in result


async def test_model_set_restores_previous_on_unexpected_failure(settings, monkeypatch):
    deps = make_deps(settings)
    old_main = deps.settings.models.main
    old_graph = deps.graph

    async def boom(*args, **kwargs):
        raise RuntimeError("provider init failed")

    monkeypatch.setattr(h, "build_graph", boom)
    result = await h.on_model_set(deps, "openai:gpt-4o-mini", 111)
    assert "ناموفق" in result
    assert deps.settings.models.main == old_main
    assert deps.graph is old_graph


def test_keyboards():
    kb = start_keyboard()
    assert len(kb.inline_keyboard) == 8  # گفتگو + تحقیق/یوتیوب + پنل/تنظیمات… به‌علاوهٔ ردیف «هفتهٔ من»
    cbs = [b.callback_data for row in kb.inline_keyboard for b in row if b.callback_data]
    assert "yt:new" in cbs
    sk = settings_keyboard("auto", is_admin=True)
    labels = [b.text for row in sk.inline_keyboard for b in row]
    assert any("✓" in lbl for lbl in labels)
    mk = memory_keyboard([])
    assert mk.inline_keyboard[-1][0].callback_data == "nav:start"


async def test_multi_turn_tool_stream_shows_only_final_answer(settings):
    """متن نوبت‌های میانی (قبل از tool-call) نباید به پاسخ نهایی بچسبد."""

    class ToolGraph(FakeGraph):
        async def astream(self, input, config=None, context=None, stream_mode=None):
            yield SimpleNamespace(content="بگذار جستجو کنم…"), {"langgraph_node": "model"}
            yield SimpleNamespace(content=None), {"langgraph_node": "tools"}
            yield SimpleNamespace(content="پاسخ نهایی"), {"langgraph_node": "model"}

    bot = FakeBot()
    deps = make_deps(settings, graph=ToolGraph())
    result = await h.on_text(deps, 1, 111, "خبر چیست؟", bot)
    assert result == "پاسخ نهایی"
    assert bot.edits[-1][0] == "پاسخ نهایی"
    assert not any("جستجو کنم" in (t or "") for t, _ in bot.edits)


async def test_tool_phase_shows_progress_feedback(settings):
    class ToolGraph(FakeGraph):
        async def astream(self, input, config=None, context=None, stream_mode=None):
            yield SimpleNamespace(content=""), {"langgraph_node": "tools"}
            yield SimpleNamespace(content="پاسخ"), {"langgraph_node": "model"}

    bot = FakeBot()
    deps = make_deps(settings, graph=ToolGraph())
    await h.on_text(deps, 1, 111, "خبر چیست؟", bot)
    assert any("🔍" in t for t, _ in bot.edits)


async def test_stale_saved_model_spec_falls_back_to_main_graph(settings, monkeypatch):
    class FakeSettingsStore:
        async def get(self, user_id):
            return {"model_spec": "1xai:qwen3.7-flash"}

    async def should_not_build(deps, spec):
        raise AssertionError(f"stale model spec should be ignored: {spec}")

    monkeypatch.setattr(h, "_graph_for_spec", should_not_build)
    deps = make_deps(settings)
    deps.settings_store = FakeSettingsStore()
    bot = FakeBot()
    result = await h.on_text(deps, 1, 111, "سلام", bot)
    assert result == "سلام دنیا"
    assert len(deps.graph.calls) == 1


async def test_second_message_while_busy_gets_notice(settings):
    import asyncio

    class SlowGraph(FakeGraph):
        def __init__(self):
            super().__init__()
            self.gate = asyncio.Event()

        async def astream(self, input, config=None, context=None, stream_mode=None):
            self.calls.append((input, config, context))
            await self.gate.wait()
            yield SimpleNamespace(content="اول"), {"langgraph_node": "model"}

    deps = make_deps(settings, graph=SlowGraph())
    bot = FakeBot()
    first = asyncio.create_task(h.on_text(deps, 1, 111, "پیام اول", bot))
    await asyncio.sleep(0.05)
    second = await asyncio.wait_for(h.on_text(deps, 1, 111, "پیام دوم", bot), timeout=2)
    assert second is None
    assert any("صبر" in t for _, t, _ in bot.sent)
    deps.graph.gate.set()
    assert await asyncio.wait_for(first, timeout=2) == "اول"
    assert len(deps.graph.calls) == 1


async def test_stream_filters_middleware_tokens(settings):
    class MixedGraph(FakeGraph):
        async def astream(self, input, config=None, context=None, stream_mode=None):
            yield SimpleNamespace(content="خلاصهٔ داخلی"), {"langgraph_node": "SummarizationMiddleware.before_model"}
            yield SimpleNamespace(content="پاسخ واقعی"), {"langgraph_node": "model"}

    bot = FakeBot()
    deps = make_deps(settings, graph=MixedGraph())
    await h.on_text(deps, 1, 111, "سلام", bot)
    assert bot.edits[-1][0] == "پاسخ واقعی"


async def test_stop_cancels_generation(settings):
    deps = make_deps(settings)

    class StopGraph(FakeGraph):
        async def astream(self, input, config=None, context=None, stream_mode=None):
            yield SimpleNamespace(content="شروع"), {"langgraph_node": "model"}
            deps.user_state[1]["stop"] = True  # کاربر دکمهٔ توقف را زد
            yield SimpleNamespace(content="ادامه"), {"langgraph_node": "model"}

    bot = FakeBot()
    deps.graph = StopGraph()
    await h.on_text(deps, 1, 111, "سلام", bot)
    assert "⛔" in bot.edits[-1][0]


async def test_memory_view_caps(settings):
    deps = make_deps(settings)
    for i in range(25):
        await deps.memory.remember(111, f"فکت شمارهٔ {i} با متن بلند " + "الف" * 200)
    text, _ = await h.on_memory_view(deps, 111)
    assert "مورد دیگر" in text
    assert len(text) < 3500


async def test_forget_callback_fits_telegram_limit(settings):
    deps = make_deps(settings)
    key = await deps.memory.remember(111, "یک فکت فارسی نسبتاً بلند برای تست اندازهٔ کال‌بک")
    facts = await deps.memory.list_facts(111)
    kb = memory_keyboard(facts)
    forget_button = next(b for row in kb.inline_keyboard for b in row if b.callback_data.startswith("forget:"))
    cb = forget_button.callback_data
    assert len(cb.encode()) <= 64
    assert cb == f"forget:{key}"
