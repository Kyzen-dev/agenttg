"""Support ticket persistence: lifecycle, ordering, replies, and per-user cleanup."""
from __future__ import annotations

from agenttg.support import SupportStore


async def _store(tmp_path):
    store = SupportStore(tmp_path / "support.db")
    await store.setup()
    return store


async def test_create_ticket_messages_and_active_lookup(tmp_path):
    store = await _store(tmp_path)
    ticket = await store.create_ticket(100, "سلام مشکل دارم")
    assert ticket["user_id"] == 100
    assert ticket["status"] == "open"
    assert ticket["closed_at"] is None

    found = await store.get_ticket(ticket["id"])
    assert found is not None and found["id"] == ticket["id"]
    active = await store.get_active_ticket(100)
    assert active["id"] == ticket["id"]

    messages = await store.list_messages(ticket["id"])
    assert len(messages) == 1
    assert messages[0]["sender"] == "user"
    assert messages[0]["sender_id"] == 100
    assert messages[0]["body"] == "سلام مشکل دارم"
    assert messages[0]["telegram_message_id"] is None

    assert await store.append_user_message(ticket["id"], "پیگیری") is True
    msgs = await store.list_messages(ticket["id"])
    assert [m["body"] for m in msgs] == ["سلام مشکل دارم", "پیگیری"]
    assert await store.append_user_message(9999, "نه") is False


async def test_status_transitions_and_ticket_priority(tmp_path):
    store = await _store(tmp_path)
    first = await store.create_ticket(1, "اول")
    second = await store.create_ticket(2, "دوم")
    third = await store.create_ticket(3, "سوم")

    # staff reply moves to pending and stores telegram_message_id
    msg_id = await store.add_staff_message(first["id"], 111, "پاسخ اول", telegram_message_id=555)
    assert msg_id is not None
    assert (await store.get_ticket(first["id"]))["status"] == "pending"

    closed_ok = await store.set_status(second["id"], "closed")
    assert closed_ok is True
    closed = await store.get_ticket(second["id"])
    assert closed["closed_at"] is not None

    assert await store.counts() == {"open": 1, "pending": 1, "closed": 1}
    ordered = await store.list_tickets()
    assert [t["id"] for t in ordered] == [third["id"], first["id"], second["id"]]
    assert [t["id"] for t in await store.list_tickets(status="closed")] == [second["id"]]

    # user follow-up reopens a closed ticket as open
    assert await store.append_user_message(second["id"], "دوباره باز شد") is True
    reopened = await store.get_ticket(second["id"])
    assert reopened["status"] == "open"
    assert reopened["closed_at"] is None
    assert await store.get_active_ticket(2) is not None
    # List puts open tickets ahead of pending regardless of updated time.
    ordered2 = await store.list_tickets(limit=3)
    assert ordered2[0]["status"] == "open"
    assert ordered2[1]["status"] == "open"
    assert ordered2[2]["status"] == "pending"

    assert await store.get_active_ticket(999) is None
    assert await store.get_ticket(999) is None
    assert await store.add_staff_message(999, 111, "x") is None
    assert await store.set_status(999, "closed") is False


async def test_find_ticket_for_staff_message_and_delete_user(tmp_path):
    store = await _store(tmp_path)
    t1 = await store.create_ticket(10, "پیام کاربر")
    t2 = await store.create_ticket(20, "کاربر دیگر")
    await store.add_staff_message(t1["id"], 111, "پاسخ", telegram_message_id=700)
    await store.add_staff_message(t2["id"], 111, "پاسخ دیگر", telegram_message_id=701)
    # user messages must not match reply lookup
    await store.append_user_message(t1["id"], "پیام کاربر دوم")

    found = await store.find_ticket_for_bot_message(10, 700)
    assert found is not None and found["id"] == t1["id"]
    assert await store.find_ticket_for_bot_message(20, 700) is None
    assert await store.find_ticket_for_bot_message(10, 999) is None

    assert await store.count_for_user(10) == 1
    listed = await store.list_for_user(10)
    assert [t["id"] for t in listed] == [t1["id"]]
    # last message included for profile/export views
    assert listed[0]["last_message"] == "پیام کاربر دوم"

    deleted = await store.delete_user(10)
    assert deleted >= 1
    assert await store.get_ticket(t1["id"]) is None
    assert await store.list_messages(t1["id"]) == []
    assert await store.get_ticket(t2["id"]) is not None


async def test_message_limit_returns_latest_in_order(tmp_path):
    store = await _store(tmp_path)
    t = await store.create_ticket(1, "m1")
    for i in range(2, 8):
        await store.append_user_message(t["id"], f"m{i}")
    msgs = await store.list_messages(t["id"], limit=3)
    assert [m["body"] for m in msgs] == ["m5", "m6", "m7"]
