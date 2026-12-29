"""Hardening tests for inline mode: dead-end button, edit fallback, job pruning."""
from types import SimpleNamespace

from agenttg.telegram.inline_handlers import (
    on_chosen_inline_result,
    on_inline_query,
    on_inline_show,
)
from tests.test_telegram_handlers import make_deps


class InlineBot:
    def __init__(self, fail_edit=False, fail_answer=False):
        self.answered = None
        self.edits = []
        self.sent = []
        self.fail_edit = fail_edit
        self.fail_answer = fail_answer
        self.username = "FjAgentbot"

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        if self.fail_answer:
            raise RuntimeError("query is too old")
        self.answered = (query_id, results, cache_time)

    async def edit_message_text(self, text, inline_message_id=None, reply_markup=None, **kw):
        if self.fail_edit:
            raise RuntimeError("message is too old")
        self.edits.append((text, inline_message_id, reply_markup))

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text))


class FakeQuery:
    def __init__(self, inline_message_id="imsg"):
        self.inline_message_id = inline_message_id
        self.answered = []

    async def answer(self, text=None, show_alert=False):
        self.answered.append((text, show_alert))


def _query(text, user_id=111):
    return SimpleNamespace(id="q1", query=text, from_user=SimpleNamespace(id=user_id))


def _chosen(result_id, user_id=111):
    return SimpleNamespace(
        result_id=result_id,
        from_user=SimpleNamespace(id=user_id),
        inline_message_id="imsg",
        query="تست",
    )


async def _noop_compute(deps, job_id, uid, text):
    deps.user_state[uid]["inline_jobs"][job_id]["result"] = "پاسخ"


async def test_pending_button_carries_job_id(settings, monkeypatch):
    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", _noop_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("سؤال"), bot)
    _, results, _ = bot.answered
    job_id = results[0].id.split("-", 1)[1]
    button = results[0].reply_markup.inline_keyboard[0][0]
    assert button.callback_data == f"inline:show:{job_id}"


async def test_inline_show_edits_message_with_result(settings):
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["inline_jobs"] = {"abc": {"query": "تست", "result": "جواب کامل"}}
    bot = InlineBot()
    query = FakeQuery()
    await on_inline_show(deps, "abc", 111, query, bot)
    assert bot.edits[0][:2] == ("جواب کامل", "imsg")
    button = bot.edits[0][2].inline_keyboard[0][0]
    assert button.url == "https://t.me/FjAgentbot"
    assert button.web_app is None
    assert query.answered == []


async def test_inline_show_pending_computes_and_edits(settings, monkeypatch):
    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", _noop_compute)
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["inline_jobs"] = {
        "abc": {"query": "تست", "result": None, "status": "queued"}
    }
    bot = InlineBot()
    query = FakeQuery()
    await on_inline_show(deps, "abc", 111, query, bot)
    assert query.answered and query.answered[0][1] is False
    assert bot.edits and bot.edits[0][:2] == ("پاسخ", "imsg")


async def test_inline_show_unknown_job_answers_alert(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    query = FakeQuery()
    await on_inline_show(deps, "missing", 111, query, bot)
    assert bot.edits == []
    assert query.answered and query.answered[0][1] is True


async def test_chosen_edit_failure_falls_back_to_send_message(settings):
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["inline_jobs"] = {"abc": {"query": "تست", "result": "جواب"}}
    bot = InlineBot(fail_edit=True)
    await on_chosen_inline_result(deps, _chosen("inline-abc"), bot)
    assert bot.sent and bot.sent[0][0] == 111
    assert "جواب" in bot.sent[0][1]


async def test_inline_jobs_are_pruned(settings, monkeypatch):
    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", _noop_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    for i in range(30):
        await on_inline_query(deps, _query(f"سؤال {i}"), bot)
    assert len(deps.user_state[111]["inline_jobs"]) <= 20


async def test_inline_answer_error_is_swallowed(settings, monkeypatch):
    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", _noop_compute)
    deps = make_deps(settings)
    bot = InlineBot(fail_answer=True)
    await on_inline_query(deps, _query("سؤال"), bot)  # must not raise


async def test_panel_keyboard_is_inline_safe():
    from agenttg.telegram.keyboards import panel_keyboard

    button = panel_keyboard("FjAgentbot").inline_keyboard[0][0]
    assert button.url == "https://t.me/FjAgentbot"
    assert button.web_app is None
    assert button.callback_data is None


async def test_fast_inline_answer_falls_back_on_capacity(settings, monkeypatch):
    from types import SimpleNamespace

    from agenttg.telegram.inline_handlers import _fast_llm_answer

    class BrokenFast:
        def __init__(self, *args, **kwargs):
            pass

        async def ainvoke(self, *args, **kwargs):
            raise RuntimeError("429 provider capacity is exhausted")

    class FakeFallback:
        async def ainvoke(self, *args, **kwargs):
            return SimpleNamespace(content="جواب از مدل جایگزین")

    monkeypatch.setattr("agenttg.telegram.inline_handlers.ChatOpenAI", BrokenFast)
    monkeypatch.setattr(
        "agenttg.telegram.inline_handlers.build_utility_model", lambda settings: FakeFallback()
    )
    assert await _fast_llm_answer("سلام", settings) == "جواب از مدل جایگزین"


async def test_on_text_ignores_message_without_text(settings):
    from types import SimpleNamespace

    from agenttg.telegram.app import _on_text

    deps = make_deps(settings)
    context = SimpleNamespace(bot_data={"deps": deps})
    update = SimpleNamespace(
        effective_message=None,
        message=None,
        effective_user=SimpleNamespace(id=111),
    )
    await _on_text(update, context)  # must not raise
