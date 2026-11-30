import time
from types import SimpleNamespace

from agenttg.telegram.reminder_handlers import on_cancel_reminder, on_reminders
from agenttg.tools.reminder_tools import reminder_tools
from tests.test_telegram_handlers import make_deps


async def test_create_reminder_tool_weekly(settings, tmp_path):
    from agenttg.reminders import ReminderStore

    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    runtime = SimpleNamespace(context={"user_id": 111, "chat_id": 222, "reminder_store": store})
    tool = reminder_tools()[0]
    result = await tool.coroutine(
        text="گزارش هفتگی",
        run_at_iso="2026-12-01T09:00:00+03:30",
        recurrence="weekly",
        runtime=runtime,
    )
    assert "✅" in result
    rows = await store.list_for_user(111)
    assert len(rows) == 1
    assert rows[0].chat_id == 222
    assert rows[0].recurrence == "weekly"
    assert rows[0].next_run_at_utc > 0


async def test_reminders_list_and_cancel(settings, tmp_path):
    from agenttg.reminders import ReminderStore

    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    rid = await store.add(111, 111, "قرآن", time.time() + 3600)
    deps = make_deps(settings)
    deps.reminders = store
    text, markup = await on_reminders(deps, 111, None)
    assert "قرآن" in text
    assert any("🗑" in b.text for row in markup.inline_keyboard for b in row)
    result = await on_cancel_reminder(deps, rid, 222)
    assert result is False
    result = await on_cancel_reminder(deps, rid, 111)
    assert result is True


async def test_reminders_empty(settings, tmp_path):
    from agenttg.reminders import ReminderStore

    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    deps = make_deps(settings)
    deps.reminders = store
    text, _ = await on_reminders(deps, 111, None)
    assert "نداری" in text
