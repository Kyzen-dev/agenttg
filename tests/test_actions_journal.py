import time

from agenttg.telegram_actions.journal import MessageJournal


async def test_record_and_search(tmp_path):
    j = MessageJournal(tmp_path / "j.db")
    await j.setup()
    await j.record(-100, 1, "علی", "سلام بچه‌ها")
    await j.record(-100, 2, "سارا", "خبرهای هوش مصنوعی چیه؟")
    await j.record(-200, 3, "علی", "چت دیگر")
    rows = await j.search(-100)
    assert len(rows) == 2
    rows_ai = await j.search(-100, query="هوش مصنوعی")
    assert len(rows_ai) == 1
    assert rows_ai[0]["user_name"] == "سارا"


async def test_search_since_filters(tmp_path):
    j = MessageJournal(tmp_path / "j.db")
    await j.setup()
    await j.record(-100, 1, "علی", "پیام قدیمی", ts=time.time() - 100000)
    await j.record(-100, 2, "علی", "پیام جدید")
    rows = await j.search(-100, hours=1)
    assert len(rows) == 1
    assert rows[0]["text"] == "پیام جدید"


async def test_stats_24h(tmp_path):
    j = MessageJournal(tmp_path / "j.db")
    await j.setup()
    await j.record(-100, 1, "علی", "a")
    await j.record(-100, 2, "علی", "b")
    await j.record(-100, 3, "سارا", "c")
    stats = await j.stats_24h(-100)
    assert stats["count"] == 3
    assert stats["unique_users"] == 2
    assert stats["top_users"][0][0] == "علی"
