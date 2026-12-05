from types import SimpleNamespace

from agenttg.telegram.inline_handlers import on_chosen_inline_result, on_inline_query
from tests.test_telegram_handlers import make_deps


class InlineBot:
    def __init__(self):
        self.answered = None
        self.inline_edits = []

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        self.answered = (query_id, results, cache_time)

    async def edit_message_text(self, text, inline_message_id=None, **kw):
        self.inline_edits.append((text, inline_message_id))


def _query(text, user_id=111):
    return SimpleNamespace(id="q1", query=text, from_user=SimpleNamespace(id=user_id))


def _chosen(result_id, user_id=111):
    return SimpleNamespace(
        result_id=result_id,
        from_user=SimpleNamespace(id=user_id),
        inline_message_id="imsg",
        query="تست",
    )


async def test_inline_empty_query_returns_guide(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("   "), bot)
    _, results, _ = bot.answered
    assert len(results) == 3
    assert "راهنما" in results[0].title


async def test_inline_valid_query_returns_pending_result(settings, monkeypatch):
    async def fake_compute(deps, job_id, uid, text):
        deps.user_state[uid]["inline_jobs"][job_id]["result"] = "پاسخ کامل"

    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", fake_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("آخرین خبرهای AI"), bot)
    _, results, cache = bot.answered
    assert results[0].id.startswith("inline-")
    assert "آماده" in results[0].title
    assert cache == 0


async def test_inline_error_returns_persian_message(settings, monkeypatch):
    async def broken(deps, job_id, uid, text):
        deps.user_state[uid]["inline_jobs"][job_id]["result"] = "⚠️ خطا"

    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", broken)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("تست"), bot)
    job_id = list(deps.user_state[111]["inline_jobs"])[0]
    await on_chosen_inline_result(deps, _chosen(f"inline-{job_id}"), bot)
    assert "⚠️" in bot.inline_edits[0][0]


async def test_inline_rate_limit_and_long_answer(settings):
    deps = make_deps(settings)
    for _ in range(8):
        deps.rate_limiter.check(222)
    bot = InlineBot()
    await on_inline_query(deps, _query("تست", user_id=222), bot)
    assert "آرام" in bot.answered[1][0].title

    deps.user_state.setdefault(111, {})["inline_jobs"] = {"abc": {"query": "تست", "result": "الف" * 4000}}
    bot2 = InlineBot()
    await on_chosen_inline_result(deps, _chosen("inline-abc"), bot2)
    assert len(bot2.inline_edits[0][0]) <= 3501
