import asyncio

import pytest
from telegram.error import BadRequest, RetryAfter

import agenttg.streaming as streaming_mod
from agenttg.streaming import ResponseStreamer


class FakeMessage:
    def __init__(self, mid):
        self.message_id = mid


class FakeBot:
    def __init__(self, retry_after_once=False, not_modified_once=False, parse_error_once=False):
        self.sent = []
        self.edits = []
        self.parse_modes = []
        self._retry_once = retry_after_once
        self._not_modified_once = not_modified_once
        self._parse_error_once = parse_error_once

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append(text)
        return FakeMessage(len(self.sent))

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kw):
        if self._retry_once:
            self._retry_once = False
            raise RetryAfter(1)
        if self._not_modified_once:
            self._not_modified_once = False
            raise BadRequest("Message is not modified")
        if self._parse_error_once:
            self._parse_error_once = False
            raise BadRequest("Can't parse entities")
        self.parse_modes.append(kw.get("parse_mode"))
        self.edits.append(text)
        return FakeMessage(message_id or 1)


@pytest.fixture
def clock(monkeypatch):
    state = {"t": 100.0}
    monkeypatch.setattr(streaming_mod.time, "monotonic", lambda: state["t"])
    return state


async def test_rapid_updates_are_throttled(clock):
    bot = FakeBot()
    s = ResponseStreamer(bot, 1, interval_s=2.0)
    await s.start()
    clock["t"] += 0.5
    await s.update("بخش اول")
    clock["t"] += 0.5
    await s.update("بخش دوم")
    assert bot.edits == []


async def test_update_after_interval_edits(clock):
    bot = FakeBot()
    s = ResponseStreamer(bot, 1, interval_s=2.0)
    await s.start()
    clock["t"] += 2.5
    await s.update("متن جدید")
    assert bot.edits == ["متن جدید"]
    clock["t"] += 0.5
    await s.update("متن جدیدتر")
    assert bot.edits == ["متن جدید"]


async def test_finish_chunks_long_text(clock):
    bot = FakeBot()
    s = ResponseStreamer(bot, 1)
    await s.start()
    long_text = ("خط متن\n" * 2000)[:10000]
    msgs = await s.finish(long_text)
    assert len(msgs) == 3
    assert all(len(m) <= 3900 for m in [bot.edits[-1], *bot.sent[1:]])


async def test_finish_retries_after_429(clock, monkeypatch):
    sleeps = []

    async def fake_sleep(x):
        sleeps.append(x)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    bot = FakeBot(retry_after_once=True)
    s = ResponseStreamer(bot, 1)
    await s.start()
    await s.finish("پاسخ نهایی")
    assert sleeps == [1]
    assert bot.edits[-1] == "پاسخ نهایی"


async def test_cancel(clock):
    bot = FakeBot()
    s = ResponseStreamer(bot, 1)
    await s.start()
    await s.cancel()
    assert "⛔" in bot.edits[-1]


async def test_chunk_respects_utf16_emoji(clock):
    from agenttg.streaming import _chunk_text, _utf16_len

    text = "😀" * 2500  # ۵۰۰۰ واحد UTF-16
    chunks = _chunk_text(text)
    assert len(chunks) == 2
    assert all(_utf16_len(c) <= 3900 for c in chunks)
    assert "".join(chunks) == text


async def test_finish_treats_not_modified_as_success(clock):
    bot = FakeBot(not_modified_once=True)
    s = ResponseStreamer(bot, 1)
    await s.start()
    await s.finish("پاسخ نهایی")
    assert bot.edits == []  # edit was a no-op, not an error


async def test_finish_falls_back_to_plain_on_parse_error(clock):
    bot = FakeBot(parse_error_once=True)
    s = ResponseStreamer(bot, 1)
    await s.start()
    await s.finish("**متن** نامعتبر")
    assert bot.parse_modes[-1] is None
    assert bot.edits[-1] == "**متن** نامعتبر"


async def test_finish_continuation_send_falls_back_to_plain_on_parse_error(clock):
    class Bot(FakeBot):
        def __init__(self):
            super().__init__()
            self.failed_once = False

        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            if kw.get("parse_mode") == "HTML" and not self.failed_once:
                self.failed_once = True
                raise BadRequest("Can't parse entities")
            self.parse_modes.append(kw.get("parse_mode"))
            self.sent.append(text)
            return FakeMessage(len(self.sent))

    bot = Bot()
    s = ResponseStreamer(bot, 1)
    await s.start()
    msgs = await s.finish("الف " * 2500)
    assert len(msgs) >= 2
    assert bot.failed_once is True
    assert None in bot.parse_modes


async def test_finish_empty_text_sends_placeholder(clock):
    bot = FakeBot()
    s = ResponseStreamer(bot, 1)
    await s.start()
    await s.finish("   ")
    assert "پاسخی ساخته نشد" in bot.edits[-1]


async def test_continuation_send_retries_429(clock, monkeypatch):
    sleeps = []

    async def fake_sleep(x):
        sleeps.append(x)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    class FlakySendBot(FakeBot):
        def __init__(self):
            super().__init__()
            self._flaky_done = False

        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            if self.sent and not self._flaky_done:  # اولین continuation
                self._flaky_done = True
                raise RetryAfter(1)
            return await super().send_message(chat_id, text, reply_markup, **kw)

    bot = FlakySendBot()
    s = ResponseStreamer(bot, 1)
    await s.start()
    long_text = ("خط متن\n" * 2000)[:10000]
    msgs = await s.finish(long_text)
    assert len(msgs) == 3
    assert sleeps == [1]


class DraftBot(FakeBot):
    def __init__(self, fail_draft=False):
        super().__init__()
        self.draft_calls = []
        self.fail_draft = fail_draft

    async def send_message_draft(self, chat_id, draft_id, text=None, **kw):
        if self.fail_draft:
            raise BadRequest("drafts unsupported")
        self.draft_calls.append((chat_id, draft_id, text, kw.get("parse_mode")))
        return True


async def test_draft_mode_streams_drafts_and_sends_final(clock):
    bot = DraftBot()
    s = ResponseStreamer(bot, 1, interval_s=2.0, use_draft=True)
    await s.start()
    assert bot.sent == []
    assert len(bot.draft_calls) == 1
    assert bot.draft_calls[-1][1] == s._draft_id

    clock["t"] += 2.5
    await s.update("متن زنده")
    assert "متن زنده" in bot.draft_calls[-1][2]
    assert bot.draft_calls[-1][3] == "HTML"

    msgs = await s.finish("پاسخ نهایی")
    assert len(msgs) == 1
    assert any("پاسخ نهایی" in m for m in bot.sent)
    assert bot.edits == []


async def test_draft_mode_finish_chunks_long_text(clock):
    bot = DraftBot()
    s = ResponseStreamer(bot, 1, use_draft=True)
    await s.start()
    long_text = ("خط متن\n" * 2000)[:10000]
    msgs = await s.finish(long_text)
    assert len(msgs) == 3
    assert len(bot.sent) == 3


async def test_draft_start_failure_falls_back_to_placeholder(clock):
    bot = DraftBot(fail_draft=True)
    s = ResponseStreamer(bot, 1, use_draft=True)
    await s.start()
    assert len(bot.sent) == 1
    assert "⏳" in bot.sent[0]
    clock["t"] += 2.5
    await s.update("متن")
    assert bot.edits[-1] == "متن"


async def test_draft_update_failure_falls_back_to_placeholder(clock):
    bot = DraftBot()
    s = ResponseStreamer(bot, 1, interval_s=0.0, use_draft=True)
    await s.start()
    assert bot.draft_calls
    bot.fail_draft = True
    await s.update("متن جایگزین")
    assert len(bot.sent) >= 1
    assert "متن جایگزین" in bot.sent[-1]


async def test_draft_cancel_sends_persisted_message(clock):
    bot = DraftBot()
    s = ResponseStreamer(bot, 1, use_draft=True)
    await s.start()
    await s.cancel()
    assert any("⛔" in m for m in bot.sent)
