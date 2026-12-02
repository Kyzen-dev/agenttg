from types import SimpleNamespace

from agenttg.telegram.document_handlers import on_docs, on_document, on_forgetdoc
from agenttg.tools.document_tools import document_tools
from tests.test_telegram_handlers import FakeBot, make_deps


async def test_document_tool_search_with_owner_filter(settings, tmp_path):
    from agenttg.docs.store import DocumentStore

    store = DocumentStore(tmp_path / "d.db")
    await store.setup()
    await store.add(111, "research.txt", [(3, "راهکار RAG و جستجو")])
    runtime = SimpleNamespace(context={"user_id": 111, "doc_store": store})
    tool = document_tools()[0]
    result = await tool.coroutine(query="RAG", runtime=runtime)
    assert "research.txt" in result
    assert "صفحهٔ 3" in result
    runtime2 = SimpleNamespace(context={"user_id": 222, "doc_store": store})
    result2 = await tool.coroutine(query="RAG", runtime=runtime2)
    assert "ندارم" in result2 or "پیدا" in result2


async def test_document_handler_add_list_delete(settings, tmp_path):
    from agenttg.docs.store import DocumentStore

    deps = make_deps(settings)
    deps.docs = DocumentStore(tmp_path / "d.db")
    await deps.docs.setup()
    path = tmp_path / "fa.txt"
    path.write_text("دادهٔ مهم فارسی", encoding="utf-8")
    bot = FakeBot()
    await on_document(deps, 111, 111, path, bot)
    text, _ = await on_docs(deps, 111)
    assert "fa.txt" in text
    assert await on_forgetdoc(deps, 1, 222) is False
    assert await on_forgetdoc(deps, 1, 111) is True


async def test_document_handler_bad_file(settings, tmp_path):
    from agenttg.docs.store import DocumentStore

    deps = make_deps(settings)
    deps.docs = DocumentStore(tmp_path / "d.db")
    await deps.docs.setup()
    bot = FakeBot()
    path = tmp_path / "bad.bin"
    path.write_bytes(b"x")
    await on_document(deps, 111, 111, path, bot)
    assert any("فرمت" in t for _, t, _ in bot.sent)
