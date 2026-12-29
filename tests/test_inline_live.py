"""Inline mode live quick answers + show-driven compute flows."""
from __future__ import annotations

from types import SimpleNamespace

from agenttg.telegram import inline_handlers as ih
from tests.test_telegram_handlers import make_deps


class InlineBot:
    def __init__(self):
        self.answered = None
        self.edits = []
        self.sent = []
        self.username = "FjAgentbot"

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        self.answered = (query_id, results, cache_time)

    async def edit_message_text(self, text, inline_message_id=None, reply_markup=None, **kw):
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


def test_quick_inline_topic_detection():
    assert ih._quick_inline_topic("قیمت دلار امروز") == "market"
    assert ih._quick_inline_topic("قیمت بیت‌کوین") == "crypto"
    assert ih._quick_inline_topic("هوای تهران") == "weather"
    assert ih._quick_inline_topic("اخبار ai") == "ai_news"
    assert ih._quick_inline_topic("اخبار فناوری") == "tech_news"
    assert ih._quick_inline_topic("اخبار روز") == "world_news"
    assert ih._quick_inline_topic("عکس گربه") is None
    assert ih._quick_inline_topic("معنی زندگی چیست؟") is None


async def test_quick_inline_answer_uses_direct_source(settings, monkeypatch):
    deps = make_deps(settings)
    seen = {}

    async def fake_direct(deps_, prompt, topic=None):
        seen["topic"] = topic
        seen["prompt"] = prompt
        return "💵 دلار: ۹۸٬۵۰۰ تومان"

    monkeypatch.setattr("agenttg.telegram.research_handlers.direct_research_answer", fake_direct)
    answer = await ih.quick_inline_answer(deps, "قیمت دلار امروز")
    assert answer == "💵 دلار: ۹۸٬۵۰۰ تومان"
    assert seen["topic"] == "market"


async def test_inline_query_quick_answer_skips_llm_and_jobs(settings, monkeypatch):
    deps = make_deps(settings)
    bot = InlineBot()

    async def fake_direct(deps_, prompt, topic=None):
        return "🌤 هوای تهران: ۱۸°"

    async def forbidden(*args, **kwargs):
        raise AssertionError("LLM must not be called for quick inline topics")

    monkeypatch.setattr("agenttg.telegram.research_handlers.direct_research_answer", fake_direct)
    monkeypatch.setattr(ih, "_fast_llm_answer", forbidden)
    await ih.on_inline_query(deps, _query("هوا تهران"), bot)
    assert bot.answered is not None
    _, results, _ = bot.answered
    first = results[0]
    assert first.id.startswith("inline-quick-")
    assert "۱۸°" in first.input_message_content.message_text
    assert "inline_jobs" not in deps.user_state.get(111, {})


async def test_inline_query_pending_text_then_show_computes(settings, monkeypatch):
    deps = make_deps(settings)
    bot = InlineBot()
    computed = []

    async def fake_compute(deps_, job_id, uid, text):
        computed.append(text)
        deps_.user_state[uid]["inline_jobs"][job_id]["result"] = "جواب کامل آزمایشی"
        deps_.user_state[uid]["inline_jobs"][job_id]["status"] = "done"

    monkeypatch.setattr(ih, "_compute_inline", fake_compute)
    await ih.on_inline_query(deps, _query("یک سؤال طولانی دربارهٔ چیزی"), bot)
    _, results, _ = bot.answered
    pending = results[0]
    assert pending.id.startswith("inline-")
    job_id = pending.id.split("-", 1)[1]
    show_cb = pending.reply_markup.inline_keyboard[0][0].callback_data
    assert show_cb == f"inline:show:{job_id}"
    assert computed == []

    query = FakeQuery()
    await ih.on_inline_show(deps, job_id, 111, query, bot)
    assert computed == ["یک سؤال طولانی دربارهٔ چیزی"]
    assert bot.edits and bot.edits[-1][0] == "جواب کامل آزمایشی"
    assert query.answered and query.answered[0][1] is False


async def test_inline_show_image_starts_job_and_edits_result(settings, monkeypatch):
    deps = make_deps(settings)
    deps.user_state.setdefault(111, {})["inline_jobs"] = {
        "img1": {
            "query": "عکس گربه",
            "prompt": "گربه",
            "kind": "image",
            "result": None,
            "status": "queued",
            "created_at": 0,
        }
    }
    bot = InlineBot()
    query = FakeQuery()
    started = []

    async def fake_start(deps_, job_id, uid, job, inline_message_id, bot_):
        started.append((job_id, inline_message_id))
        job["result"] = "🖼 تصویر گربه آماده شد"
        job["status"] = "done"
        return None

    monkeypatch.setattr(ih, "_start_inline_image", fake_start)
    await ih.on_inline_show(deps, "img1", 111, query, bot)
    assert started == [("img1", "imsg")]
    assert query.answered and "ساخت تصویر" in (query.answered[0][0] or "")
    assert bot.edits and bot.edits[0][0] == "🖼 تصویر گربه آماده شد"
