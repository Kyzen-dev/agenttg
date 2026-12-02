import pytest

from agenttg.docs.store import DocumentStore


async def test_add_search_and_owner_isolation(tmp_path):
    store = DocumentStore(tmp_path / "d.db")
    await store.setup()
    doc_id = await store.add(111, "report.txt", [(1, "هوش مصنوعی و یادگیری ماشین"), (2, "نتایج تحقیق")])
    assert doc_id > 0
    rows = await store.search(111, "هوش مصنوعی")
    assert len(rows) == 1
    assert rows[0]["page"] == 1
    assert "هوش مصنوعی" in rows[0]["snippet"]
    assert await store.search(222, "هوش مصنوعی") == []


async def test_list_and_delete(tmp_path):
    store = DocumentStore(tmp_path / "d.db")
    await store.setup()
    doc_id = await store.add(111, "a.txt", [(1, "متن الف")])
    await store.add(111, "b.txt", [(1, "متن ب")])
    assert len(await store.list(111)) == 2
    assert await store.delete(doc_id, 222) is False
    assert await store.delete(doc_id, 111) is True
    assert len(await store.list(111)) == 1


async def test_search_empty_query(tmp_path):
    store = DocumentStore(tmp_path / "d.db")
    await store.setup()
    await store.add(111, "a.txt", [(1, "متن")])
    assert await store.search(111, "") == []
