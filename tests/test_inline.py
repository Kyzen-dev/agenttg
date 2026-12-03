from types import SimpleNamespace

from agenttg.telegram.inline_handlers import on_inline_query
from tests.test_telegram_handlers import make_deps


class InlineGraph:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def ainvoke(self, input, config=None, context=None):
        self.calls.append((input, config, context))
        if self.error:
            raise self.error
        return {"messages": [SimpleNamespace(content="پاسخ نمونه از دستیار")]}


class InlineBot:
    def __init__(self):
        self.answered = None

    async def answer_inline_query(self, query_id, results, cache_time=0):
        self.answered = (query_id, results, cache_time)


def _query(text, user_id=111):
    return SimpleNamespace(id="q1", query=text, from_user=SimpleNamespace(id=user_id))


async def test_inline_empty_query_returns_guide(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("   "), bot)
    _, results, _ = bot.answered
    assert len(results) == 3
    assert "راهنما" in results[0].title


async def test_inline_valid_query_returns_answer(settings, monkeypatch):
    async def fake_answer(deps, text, user_id):
        return "پاسخ نمونه از دستیار"

    monkeypatch.setattr("agenttg.telegram.inline_handlers._direct_answer", fake_answer)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("آخرین خبرهای AI"), bot)
    _, results, cache = bot.answered
    assert results[0].title == "پاسخ دستیار"
    assert results[0].input_message_content.message_text == "پاسخ نمونه از دستیار"
    assert cache == 0


async def test_inline_error_returns_persian_message(settings, monkeypatch):
    async def broken(deps, text, user_id):
        raise RuntimeError("down")

    monkeypatch.setattr("agenttg.telegram.inline_handlers._direct_answer", broken)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("تست"), bot)
    _, results, _ = bot.answered
    assert "⚠️" in results[0].input_message_content.message_text


async def test_inline_rate_limit_and_long_answer(settings, monkeypatch):
    deps = make_deps(settings)
    deps.user_state[222] = {}
    for _ in range(8):
        deps.rate_limiter.check(222)
    bot = InlineBot()
    await on_inline_query(deps, _query("تست", user_id=222), bot)
    _, results, _ = bot.answered
    assert "آرام" in results[0].title

    class LongAnswer:
        @staticmethod
        async def answer(deps, text, user_id):
            return "الف" * 4000

    monkeypatch.setattr("agenttg.telegram.inline_handlers._direct_answer", LongAnswer.answer)
    deps2 = make_deps(settings)
    bot2 = InlineBot()
    await on_inline_query(deps2, _query("تست"), bot2)
    _, results2, _ = bot2.answered
    assert len(results2[0].input_message_content.message_text) <= 3501
