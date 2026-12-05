import asyncio

from agenttg.telegram.inline_handlers import on_chosen_inline_result, on_inline_query
from tests.test_telegram_handlers import make_deps


class InlineQuery:
    def __init__(self, text):
        from types import SimpleNamespace

        self.id = "q1"
        self.query = text
        self.from_user = SimpleNamespace(id=111)


class InlineBot:
    def __init__(self):
        self.answered = None
        self.inline_edits = []

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        self.answered = (results, cache_time)

    async def edit_message_text(self, text, inline_message_id=None, **kw):
        self.inline_edits.append((text, inline_message_id))


async def test_inline_answers_immediately_with_pending_card(settings, monkeypatch):
    async def fake_compute(deps, job_id, uid, text):
        await asyncio.sleep(0.01)
        deps.user_state[uid]["inline_jobs"][job_id]["result"] = "پاسخ کامل"

    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", fake_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, InlineQuery("سلام"), bot)
    assert bot.answered is not None
    assert "آماده" in bot.answered[0][0].title


async def test_chosen_result_edits_inline_message(settings, monkeypatch):
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["inline_jobs"] = {"abc": {"query": "سلام", "result": "پاسخ کامل"}}
    bot = InlineBot()

    class Chosen:
        from_user = type("U", (), {"id": 111})()
        result_id = "inline-abc"
        inline_message_id = "imsg-1"
        query = "سلام"

    await on_chosen_inline_result(deps, Chosen(), bot)
    assert bot.inline_edits
    assert "پاسخ کامل" in bot.inline_edits[0][0]
