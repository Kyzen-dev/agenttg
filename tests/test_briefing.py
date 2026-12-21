import time

from agenttg.briefing import build_briefing, send_briefing
from agenttg.reminders import ReminderStore
from tests.test_telegram_handlers import make_deps


class FakeSearch:
    async def ainvoke(self, args):
        return "خبر جدید هوش مصنوعی\nhttps://example.com/ai\nتوضیح کوتاه"


async def test_briefing_contains_today_reminders_and_news(settings, tmp_path, monkeypatch):
    import jdatetime

    class Holder:
        def __init__(self, d):
            self._d = d

        def date(self):
            return self._d

    seen = []

    def fromgregorian(datetime):
        seen.append(datetime)
        return Holder(jdatetime.date(1405, 9, 15 if len(seen) == 1 else 16))

    monkeypatch.setattr("agenttg.briefing.jdatetime.datetime.now", lambda: Holder(jdatetime.date(1405, 9, 15)))
    monkeypatch.setattr("agenttg.briefing.jdatetime.datetime.fromgregorian", fromgregorian)
    monkeypatch.setattr("agenttg.briefing._today_jalali", lambda: "۱۵ آذر ۱۴۰۵")
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    await store.add(111, 111, "جلسه امروز", time.time() + 3600)
    await store.add(111, 111, "کار فردا", time.time() + 90000)
    deps = make_deps(settings)
    deps.reminders = store
    monkeypatch.setattr("agenttg.briefing.web_search_tool", lambda tools: FakeSearch())
    text = await build_briefing(deps, 111)
    assert "جلسه امروز" in text
    assert "کار فردا" not in text
    assert "خبر جدید هوش مصنوعی" in text
    assert "https://example.com/ai" in text


async def test_briefing_search_failure_does_not_break(settings, tmp_path, monkeypatch):
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    deps = make_deps(settings)
    deps.reminders = store

    class BrokenSearch:
        async def ainvoke(self, args):
            raise RuntimeError("down")

    monkeypatch.setattr("agenttg.briefing.web_search_tool", lambda tools: BrokenSearch())
    text = await build_briefing(deps, 111)
    assert "Briefing" in text
    assert "در دسترس نیست" in text


async def test_send_briefing_to_user(settings, tmp_path):
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    deps = make_deps(settings)
    deps.reminders = store

    class Bot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, **kwargs):
            self.sent.append((chat_id, text))

    bot = Bot()
    result = await send_briefing(deps, 111, bot)
    assert result is True
    assert bot.sent[0][0] == 111
