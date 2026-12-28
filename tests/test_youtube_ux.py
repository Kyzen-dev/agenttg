"""YouTube UX tests: command, auto-detected links, buttons, caching, errors and callbacks."""
from types import SimpleNamespace

from agenttg.telegram import app as app_module
from agenttg.telegram import youtube_handlers as yt
from agenttg.tools.youtube import extract_video_id, timed_transcript_text
from tests.test_telegram_handlers import make_deps

VIDEO = "dQw4w9WgXcQ"
URL = f"https://www.youtube.com/watch?v={VIDEO}"


class FakeBot:
    def __init__(self):
        self.sent = []
        self.edits = []
        self._next = 1

    async def send_message(self, chat_id, text, **kw):
        mid = self._next
        self._next += 1
        self.sent.append({
            "chat_id": chat_id, "text": text, "markup": kw.get("reply_markup"),
            "mid": mid, "parse_mode": kw.get("parse_mode"),
        })
        return SimpleNamespace(message_id=mid)

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kw):
        self.edits.append({
            "chat_id": chat_id, "message_id": message_id, "text": text,
            "markup": kw.get("reply_markup"), "parse_mode": kw.get("parse_mode"),
        })
        return SimpleNamespace(message_id=message_id)


class FakeModel:
    def __init__(self, content="**تیتر ویدیو**\n- نکتهٔ اول", fail=False):
        self.content = content
        self.fail = fail
        self.calls = []

    async def ainvoke(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.fail:
            raise RuntimeError("model down")
        return SimpleNamespace(content=self.content)


async def fake_fetcher(video_id, languages):
    return [
        {"text": "سلام دنیا", "start": 0, "duration": 2},
        {"text": "این یک ویدیوی تستی است", "start": 65, "duration": 3},
    ]


def test_extract_youtube_link_variants():
    assert yt.extract_youtube_link(URL) == URL
    assert yt.extract_youtube_link("https://youtu.be/dQw4w9WgXcQ?t=10") == "https://youtu.be/dQw4w9WgXcQ?t=10"
    assert yt.extract_youtube_link("https://youtube.com/shorts/dQw4w9WgXcQ.") == "https://youtube.com/shorts/dQw4w9WgXcQ"
    assert yt.extract_youtube_link("سلام خوبی؟") is None
    assert extract_video_id(yt.extract_youtube_link("https://youtu.be/dQw4w9WgXcQ")) == VIDEO


def test_timed_transcript_text():
    segs = [{"text": "سلام", "start": 65, "duration": 2}, {"text": "پایان", "start": 3601, "duration": 1}]
    text = timed_transcript_text(segs)
    assert "[01:05] سلام" in text
    assert "[60:01] پایان" in text
    assert len(timed_transcript_text(segs, max_chars=10)) <= 10


def test_youtube_result_keyboard_and_callback_lengths():
    kb = yt.youtube_result_keyboard(VIDEO, "short")
    flat = [b for row in kb.inline_keyboard for b in row]
    labels = [b.text for b in flat]
    assert any("✅" in label and "کوتاه" in label for label in labels)
    callbacks = [b.callback_data for b in flat if b.callback_data]
    assert f"yt:short:{VIDEO}" in callbacks
    assert f"yt:timed:{VIDEO}" in callbacks
    assert "yt:new" in callbacks
    assert all(len(cb.encode("utf-8")) <= 64 for cb in callbacks)
    urls = [b.url for b in flat if b.url]
    assert any(VIDEO in url for url in urls)
    error_kb = yt.youtube_error_keyboard(VIDEO)
    assert f"yt:go:{VIDEO}" in [b.callback_data for row in error_kb.inline_keyboard for b in row]


async def test_handle_summary_success_cache_and_style_switch(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    model = FakeModel()
    calls = []

    async def tracked(video_id, languages):
        calls.append((video_id, languages))
        return await fake_fetcher(video_id, languages)

    ok = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=model, fetcher=tracked
    )
    assert ok is True
    assert calls == [(VIDEO, ["fa", "en"])]
    assert bot.sent[0]["text"].startswith("⏳")
    final = bot.edits[-1]
    assert "خلاصهٔ ویدیو" in final["text"]
    assert "<b>تیتر ویدیو</b>" in final["text"]
    assert final["parse_mode"] == "HTML"
    callbacks = [
        b.callback_data for row in final["markup"].inline_keyboard for b in row if b.callback_data
    ]
    assert f"yt:short:{VIDEO}" in callbacks and f"yt:timed:{VIDEO}" in callbacks

    model2 = FakeModel("خلاصهٔ کوتاه")
    ok2 = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "short", model=model2, fetcher=tracked
    )
    assert ok2 is True
    assert len(calls) == 1  # transcript cached
    assert "حداکثر ۳" in model2.calls[0][0][0].content
    assert "خلاصهٔ کوتاه" in bot.edits[-1]["text"]
    labels = [b.text for row in bot.edits[-1]["markup"].inline_keyboard for b in row]
    assert any("✅" in label and "کوتاه" in label for label in labels)

    # Switching back to a cached style must not call the model again.
    model3 = FakeModel(fail=True)
    ok3 = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=model3, fetcher=tracked
    )
    assert ok3 is True
    assert model3.calls == []
    assert "خلاصهٔ ویدیو" in bot.edits[-1]["text"]


async def test_shared_transcript_cache_avoids_refetch_for_another_user(settings, monkeypatch):
    yt.clear_transcript_cache()
    deps = make_deps(settings)
    bot = FakeBot()
    calls = []

    async def fake_real(video_id, languages, **kwargs):
        calls.append(video_id)
        return [{"text": "سلام دنیا", "start": 0.0, "duration": 1.0}]

    monkeypatch.setattr(yt, "fetch_transcript", fake_real)
    ok = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=FakeModel(), fetcher=yt.fetch_transcript
    )
    assert ok is True
    assert calls == [VIDEO]

    ok2 = await yt.handle_youtube_summarize(
        deps, bot, 1, 111, VIDEO, "short", model=FakeModel("خلاصه"),
        fetcher=yt.fetch_transcript,
    )
    assert ok2 is True
    assert calls == [VIDEO]
    yt.clear_transcript_cache()


async def test_handle_summary_timed_uses_timestamped_material(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    model = FakeModel("⏱ [01:05] نکته")
    ok = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "timed", model=model, fetcher=fake_fetcher
    )
    assert ok is True
    human = model.calls[0][0][1].content
    assert "[01:05]" in human
    assert "زمان‌بندی‌شده" in model.calls[0][0][0].content


async def test_handle_summary_fetch_error_shows_retry_button(settings):
    deps = make_deps(settings)
    bot = FakeBot()

    async def broken(video_id, languages):
        raise RuntimeError("no transcript")

    ok = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=FakeModel(), fetcher=broken
    )
    assert ok is False
    last = bot.edits[-1]
    assert "❌" in last["text"]
    cbs = [b.callback_data for row in last["markup"].inline_keyboard for b in row if b.callback_data]
    assert f"yt:go:{VIDEO}" in cbs


async def test_handle_summary_empty_transcript_and_model_failure(settings):
    deps = make_deps(settings)
    bot = FakeBot()

    async def empty(video_id, languages):
        return []

    ok = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=FakeModel(), fetcher=empty
    )
    assert ok is False
    assert "خالی" in bot.edits[-1]["text"]

    ok2 = await yt.handle_youtube_summarize(
        deps, bot, 1, 222, VIDEO, "standard", model=FakeModel(fail=True), fetcher=fake_fetcher
    )
    assert ok2 is False
    assert "خلاصه‌سازی الان ممکن نشد" in bot.edits[-1]["text"]


async def test_on_youtube_command_prompts_and_processes_url(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    res = await yt.on_youtube_command(deps, bot, 10, 222, None)
    assert res is None
    assert deps.user_state[222]["awaiting_youtube"] is True
    assert "لینک ویدیوی یوتیوب" in bot.sent[-1]["text"]

    bot2 = FakeBot()
    res2 = await yt.on_youtube_command(
        deps, bot2, 10, 222, URL, model=FakeModel(), fetcher=fake_fetcher
    )
    assert res2 is True
    assert "awaiting_youtube" not in deps.user_state[222]
    assert any("خلاصهٔ ویدیو" in e["text"] for e in bot2.edits)

    bot3 = FakeBot()
    res3 = await yt.on_youtube_command(deps, bot3, 10, 222, "https://example.com/nope")
    assert res3 is False
    assert "⚠️" in bot3.sent[-1]["text"]


async def test_on_youtube_text_requires_valid_link(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    deps.user_state[222] = {"awaiting_youtube": True}
    handled = await yt.on_youtube_text(deps, bot, 10, 222, "سلام دوست من")
    assert handled is True
    assert deps.user_state[222]["awaiting_youtube"] is True
    assert "معتبر پیدا نشد" in bot.sent[-1]["text"]

    bot2 = FakeBot()
    await yt.on_youtube_text(
        deps, bot2, 10, 222, URL, model=FakeModel(), fetcher=fake_fetcher
    )
    assert "awaiting_youtube" not in deps.user_state[222]
    assert any("خلاصهٔ ویدیو" in e["text"] for e in bot2.edits)


async def test_on_youtube_link_detected_teaser_buttons(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    ok = await yt.on_youtube_link_detected(deps, bot, 10, 222, f"این رو ببین {URL}")
    assert ok is True
    markup = bot.sent[-1]["markup"]
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert f"yt:go:{VIDEO}" in cbs
    assert await yt.on_youtube_link_detected(deps, bot, 10, 222, "بدون لینک") is False


async def test_callback_routes_youtube(settings, monkeypatch):
    deps = make_deps(settings)
    calls = []

    async def fake_handle(deps_arg, bot, chat_id, uid, video_id, style, **kw):
        calls.append((chat_id, uid, video_id, style, kw.get("edit_message_id")))
        return True

    monkeypatch.setattr(app_module, "handle_youtube_summarize", fake_handle)

    class Query:
        def __init__(self, data):
            self.data = data
            self.edited = None
            self.message = SimpleNamespace(message_id=77, text="old")

        async def answer(self, *a, **k):
            pass

        async def edit_message_text(self, text, reply_markup=None):
            self.edited = text

    def update_for(q):
        return SimpleNamespace(
            callback_query=q,
            effective_user=SimpleNamespace(id=222),
            effective_chat=SimpleNamespace(id=55, type="private"),
        )

    context = SimpleNamespace(bot_data={"deps": deps}, bot=SimpleNamespace())
    q1 = Query(f"yt:go:{VIDEO}")
    await app_module._on_callback(update_for(q1), context)
    assert calls[-1] == (55, 222, VIDEO, "standard", 77)

    q2 = Query(f"yt:full:{VIDEO}")
    await app_module._on_callback(update_for(q2), context)
    assert calls[-1] == (55, 222, VIDEO, "full", 77)

    q3 = Query("yt:new")
    await app_module._on_callback(update_for(q3), context)
    assert deps.user_state[222]["awaiting_youtube"] is True
    assert "لینک ویدیوی یوتیوب" in q3.edited
