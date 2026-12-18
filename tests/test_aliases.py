"""Per-user chat aliases for human names instead of numeric IDs."""
from agenttg.telegram_actions.aliases import AliasStore


async def test_alias_roundtrip_and_isolation(tmp_path):
    store = AliasStore(tmp_path / "actions.db")
    await store.setup()

    await store.set(1, "@Ali", 123, "علی")
    value = await store.get(1, "ali")
    assert value == {"chat_id": 123, "title": "علی"}
    assert await store.get(2, "ali") is None

    await store.set(1, "ali", 456)
    assert (await store.get(1, "ALI"))["chat_id"] == 456
    assert len(await store.list(1)) == 1

    assert await store.delete(1, "ali") is True
    assert await store.get(1, "ali") is None
