"""Tests for inline token optimization, lazy answers, image generation and edge cases."""
import asyncio
from types import SimpleNamespace

from telegram import InputMediaPhoto

from agenttg.telegram import inline_handlers as inline
from agenttg.telegram.inline_handlers import (
    on_chosen_inline_result,
    on_inline_query,
    parse_inline_image_prompt,
)
from tests.test_telegram_handlers import make_deps


class InlineBot:
    def __init__(self, fail_media=False):
        self.answered = None
        self.edits = []
        self.messages = []
        self.sent_photos = []
        self.media_edits = []
        self.fail_media = fail_media
        self.username = "FjAgentbot"

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        self.answered = (query_id, results, cache_time)

    async def edit_message_text(self, text, inline_message_id=None, reply_markup=None, **kw):
        self.edits.append((text, inline_message_id, reply_markup))

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.messages.append((chat_id, text))

    async def edit_message_media(self, media, inline_message_id=None, reply_markup=None, **kw):
        if self.fail_media:
            raise RuntimeError("media edit failed")
        assert isinstance(media, InputMediaPhoto)
        self.media_edits.append((media, inline_message_id, reply_markup))

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        data = photo.getvalue() if hasattr(photo, "getvalue") else photo
        self.sent_photos.append((chat_id, data, caption))


class FakeCredits:
    def __init__(self, balance=1):
        self.balance = balance
        self.spends = []
        self.refunds = []

    async def spend(self, uid, amount, reason):
        if self.balance < amount:
            return False
        self.balance -= amount
        self.spends.append((uid, amount, reason))
        return True

    async def add(self, uid, amount, reason):
        self.balance += amount
        self.refunds.append((uid, amount, reason))


def _query(text, user_id=111):
    return SimpleNamespace(id="q1", query=text, from_user=SimpleNamespace(id=user_id))


def _chosen(result_id, query="تست", user_id=111, inline_message_id="imsg"):
    return SimpleNamespace(
        result_id=result_id,
        from_user=SimpleNamespace(id=user_id),
        inline_message_id=inline_message_id,
        query=query,
    )


def test_parse_inline_image_prompt_variants():
    assert parse_inline_image_prompt("عکس گربهٔ نارنجی") == "گربهٔ نارنجی"
    assert parse_inline_image_prompt("تصویر: جنگل مه‌آلود") == "جنگل مه‌آلود"
    assert parse_inline_image_prompt("draw a red fox") == "a red fox"
    assert parse_inline_image_prompt("عکس") == ""
    assert parse_inline_image_prompt("   ") is None
    assert parse_inline_image_prompt("سلام حالا چطوری؟") is None
    assert len(parse_inline_image_prompt("عکس " + "x" * 500)) == inline.INLINE_IMAGE_PROMPT_MAX_CHARS


async def test_inline_query_is_lazy_and_does_not_burn_tokens_per_keystroke(settings, monkeypatch):
    calls = []

    async def fake_compute(deps, job_id, uid, text):
        calls.append((job_id, text))

    monkeypatch.setattr(inline, "_compute_inline", fake_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    for i in range(10):
        await on_inline_query(deps, _query(f"سلام {i}"), bot)
    await asyncio.sleep(0)
    assert calls == []
    assert deps.inline_inflight == 0
    assert len(deps.user_state[111]["inline_jobs"]) == 10


async def test_inline_query_rate_limit_uses_peek_without_consuming(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    for i in range(12):
        await on_inline_query(deps, _query(f"سؤال {i}"), bot)
        assert bot.answered[1][0].title != "کمی آرام‌تر"
    for _ in range(8):
        deps.rate_limiter.check(222)
    await on_inline_query(deps, _query("تست", user_id=222), bot)
    assert "آرام" in bot.answered[1][0].title


async def test_inline_done_answer_is_cached_and_reused(settings, monkeypatch):
    calls = []

    async def fake_compute(deps, job_id, uid, text):
        calls.append(text)

    monkeypatch.setattr(inline, "_compute_inline", fake_compute)
    deps = make_deps(settings)
    jobs = deps.user_state.setdefault(111, {}).setdefault("inline_jobs", {})
    jobs["cached"] = {
        "query": "پایتخت فرانسه؟",
        "query_norm": "پایتخت فرانسه؟",
        "kind": "text",
        "result": "پاریس",
        "status": "done",
        "created_at": __import__("time").time(),
    }
    bot = InlineBot()
    await on_inline_query(deps, _query("  پایتخت   فرانسه؟ "), bot)
    results = bot.answered[1]
    assert results[0].id == "inline-cached"
    assert "آماده" in results[0].title
    assert results[0].input_message_content.message_text == "پاریس"
    assert calls == []


async def test_inline_same_pending_job_is_reused(settings, monkeypatch):
    monkeypatch.setattr(inline, "_compute_inline", _noop)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("یک سؤال"), bot)
    first_id = bot.answered[1][0].id
    await on_inline_query(deps, _query("یک  سؤال"), bot)
    second_id = bot.answered[1][0].id
    assert first_id == second_id
    assert len(deps.user_state[111]["inline_jobs"]) == 1


async def _noop(deps, job_id, uid, text):
    return None


async def test_inline_expired_jobs_are_pruned(settings, monkeypatch):
    monkeypatch.setattr(inline, "_compute_inline", _noop)
    deps = make_deps(settings)
    jobs = deps.user_state.setdefault(111, {}).setdefault("inline_jobs", {})
    jobs["old"] = {
        "query": "قدیمی",
        "kind": "text",
        "result": "x",
        "status": "done",
        "created_at": 1.0,
    }
    bot = InlineBot()
    await on_inline_query(deps, _query("تازه"), bot)
    assert "old" not in jobs


async def test_inline_long_query_is_rejected_with_guide(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("س" * (inline.MAX_INLINE_QUERY_CHARS + 1)), bot)
    assert "طولانی" in bot.answered[1][0].title


async def test_inline_image_generates_and_edits_inline_message(settings, monkeypatch):
    engineered = []
    generated = []

    async def fake_engineer(prompt, *, genre="cinematic", light="golden", aspect="1:1", settings=None, llm=None):
        engineered.append(prompt)
        return "a cute orange cat, soft light"

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model=None, size="1024x1024", n=1):
            generated.append((prompt, model, size, n))
            return [b"\x89PNGinline"]

    monkeypatch.setattr(inline, "engineer_image_prompt", fake_engineer)
    monkeypatch.setattr(inline, "ImageClient", FakeImages)
    deps = make_deps(settings)
    credits = FakeCredits(balance=2)
    deps.credits = credits
    bot = InlineBot()
    await on_inline_query(deps, _query("عکس گربهٔ نارنجی", user_id=222), bot)
    results = bot.answered[1]
    assert "🖼" in results[0].title
    assert "۱ اعتبار" in results[0].description
    job_id = results[0].id.split("-", 1)[1]
    assert results[0].reply_markup.inline_keyboard[0][0].callback_data == f"inline:show:{job_id}"

    await on_chosen_inline_result(deps, _chosen(f"inline-{job_id}", "عکس گربهٔ نارنجی", user_id=222), bot)
    assert credits.balance == 1
    assert credits.spends == [(222, 1, "inline_image")]
    assert engineered == ["گربهٔ نارنجی"]
    assert generated and generated[0][0] == "a cute orange cat, soft light"
    assert len(bot.media_edits) == 1
    media, inline_message_id, markup = bot.media_edits[0]
    assert inline_message_id == "imsg"
    assert "گربهٔ نارنجی" in media.caption
    assert markup is not None
    job = deps.user_state[222]["inline_jobs"][job_id]
    assert job["delivery"] == "inline"
    assert job["status"] == "done"


async def test_inline_image_falls_back_to_dm_when_media_edit_fails(settings, monkeypatch):
    async def fake_engineer(prompt, **kwargs):
        return prompt

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model=None, size="1024x1024", n=1):
            return [b"\x89PNGinline"]

    monkeypatch.setattr(inline, "engineer_image_prompt", fake_engineer)
    monkeypatch.setattr(inline, "ImageClient", FakeImages)
    deps = make_deps(settings)
    credits = FakeCredits(balance=1)
    deps.credits = credits
    bot = InlineBot(fail_media=True)
    await on_inline_query(deps, _query("عکس جنگل", user_id=222), bot)
    job_id = bot.answered[1][0].id.split("-", 1)[1]
    await on_chosen_inline_result(
        deps, _chosen(f"inline-{job_id}", "عکس جنگل", user_id=222), bot
    )
    assert bot.sent_photos and bot.sent_photos[0][0] == 222
    assert credits.balance == 0 and credits.refunds == []
    assert deps.user_state[222]["inline_jobs"][job_id]["delivery"] == "dm"
    assert "چت خصوصی" in bot.edits[-1][0]


async def test_inline_image_refunds_on_generation_error(settings, monkeypatch):
    async def fake_engineer(prompt, **kwargs):
        return prompt

    class FailingImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model=None, size="1024x1024", n=1):
            raise RuntimeError("boom")

    monkeypatch.setattr(inline, "engineer_image_prompt", fake_engineer)
    monkeypatch.setattr(inline, "ImageClient", FailingImages)
    deps = make_deps(settings)
    credits = FakeCredits(balance=1)
    deps.credits = credits
    bot = InlineBot()
    await on_inline_query(deps, _query("عکس دریا", user_id=222), bot)
    job_id = bot.answered[1][0].id.split("-", 1)[1]
    await on_chosen_inline_result(
        deps, _chosen(f"inline-{job_id}", "عکس دریا", user_id=222), bot
    )
    assert credits.balance == 1
    assert credits.refunds == [(222, 1, "refund:inline_image")]
    assert "⚠️" in bot.edits[-1][0]


async def test_inline_image_requires_credit(settings, monkeypatch):
    class ShouldNotRun:
        def __init__(self, settings):
            pass

        async def generate(self, *args, **kwargs):
            raise AssertionError("must not generate without credits")

    monkeypatch.setattr(inline, "ImageClient", ShouldNotRun)
    deps = make_deps(settings)
    deps.credits = FakeCredits(balance=0)
    bot = InlineBot()
    await on_inline_query(deps, _query("عکس ماشین", user_id=222), bot)
    job_id = bot.answered[1][0].id.split("-", 1)[1]
    await on_chosen_inline_result(
        deps, _chosen(f"inline-{job_id}", "عکس ماشین", user_id=222), bot
    )
    assert "اعتبار" in bot.edits[-1][0]
    assert deps.user_state[222]["inline_jobs"][job_id]["status"] == "error"


async def test_inline_image_duplicate_chosen_uses_saved_asset(settings, monkeypatch, tmp_path):
    async def fake_engineer(prompt, **kwargs):
        return prompt

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model=None, size="1024x1024", n=1):
            return [b"\x89PNGinline"]

    class FakeAssets:
        def __init__(self):
            self.path = tmp_path / "pic.png"
            self.path.write_bytes(b"\x89PNGinline")

        async def add(self, user_id, data, prompt, genre, light, aspect, kind):
            return {"id": "asset1"}

        async def get(self, user_id, asset_id):
            return {"id": asset_id, "path": self.path}

    monkeypatch.setattr(inline, "engineer_image_prompt", fake_engineer)
    monkeypatch.setattr(inline, "ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.image_assets = FakeAssets()
    deps.credits = FakeCredits(balance=5)
    bot = InlineBot()
    await on_inline_query(deps, _query("عکس کوه", user_id=222), bot)
    job_id = bot.answered[1][0].id.split("-", 1)[1]
    await on_chosen_inline_result(
        deps, _chosen(f"inline-{job_id}", "عکس کوه", user_id=222, inline_message_id="im1"), bot
    )
    await on_chosen_inline_result(
        deps, _chosen(f"inline-{job_id}", "عکس کوه", user_id=222, inline_message_id="im2"), bot
    )
    assert [msg_id for _, msg_id, _ in bot.media_edits] == ["im1", "im2"]
    assert deps.credits.balance == 4


async def test_chosen_missing_job_is_rebuilt_from_query(settings, monkeypatch):
    calls = []

    async def fake_compute(deps, job_id, uid, text):
        calls.append(text)
        deps.user_state[uid]["inline_jobs"][job_id]["result"] = "پاسخ بازسازی‌شده"
        deps.user_state[uid]["inline_jobs"][job_id]["status"] = "done"

    monkeypatch.setattr(inline, "_compute_inline", fake_compute)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_chosen_inline_result(
        deps, _chosen("inline-gone", "سؤال قبلی"), bot
    )
    assert calls == ["سؤال قبلی"]
    assert bot.edits and "پاسخ بازسازی‌شده" in bot.edits[-1][0]
