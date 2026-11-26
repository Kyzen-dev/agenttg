import asyncio

import pytest
from telegram.error import RetryAfter

import agenttg.streaming as streaming_mod
from agenttg.streaming import ResponseStreamer


class FakeMessage:
    def __init__(self, mid):
        self.message_id = mid


class FakeBot:
    def __init__(self, retry_after_once=False):
        self.sent = []
        self.edits = []
        self._retry_once = retry_after_once

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append(text)
        return FakeMessage(len(self.sent))

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kw):
        if self._retry_once:
            self._retry_once = False
            raise RetryAfter(1)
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
