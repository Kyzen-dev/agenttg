import time

import pytest

from agenttg.reminders import ReminderScheduler, ReminderStore


async def test_add_due_and_once_mark_fired(tmp_path):
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    now = time.time()
    rid = await store.add(111, 111, "جلسه", now - 1, "once")
    due = await store.due(now)
    assert len(due) == 1 and due[0].id == rid and due[0].text == "جلسه"
    await store.mark_fired(due[0])
    assert await store.due(now) == []
    assert (await store.list_for_user(111))[0].enabled is False


async def test_daily_and_weekly_recurrence(tmp_path):
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    now = time.time()
    daily = await store.add(111, 111, "آب", now - 10, "daily")
    weekly = await store.add(111, 111, "گزارش", now - 10, "weekly")
    for r in await store.due(now):
        before = r.next_run_at_utc
        await store.mark_fired(r)
        updated = {item.id: item for item in await store.list_for_user(111)}
        after = updated[r.id].next_run_at_utc
        if r.recurrence == "daily":
            assert after == pytest.approx(before + 86400)
        else:
            assert after == pytest.approx(before + 604800)
        assert r.enabled is True
    assert daily and weekly


async def test_cancel_only_owner_and_restart(tmp_path):
    path = tmp_path / "r.db"
    store = ReminderStore(path)
    await store.setup()
    rid = await store.add(111, 111, "تست", time.time() + 1000)
    assert await store.cancel(rid, 222) is False
    assert await store.cancel(rid, 111) is True
    restarted = ReminderStore(path)
    await restarted.setup()
    assert (await restarted.list_for_user(111))[0].enabled is False


async def test_scheduler_sends_due_message(tmp_path):
    class Bot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, **kwargs):
            self.sent.append((chat_id, text))

    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    now = time.time()
    await store.add(111, 222, "قرآن", now - 1)
    bot = Bot()
    scheduler = ReminderScheduler(store, bot)
    sent = await scheduler.tick(now)
    assert sent == 1
    assert bot.sent[0][0] == 222
    assert "⏰" in bot.sent[0][1] and "قرآن" in bot.sent[0][1]
