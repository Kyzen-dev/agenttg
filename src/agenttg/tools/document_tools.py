"""Document search tools for the agent."""
from __future__ import annotations

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool

from agenttg.docs.store import DocumentStore


@tool
async def search_document(query: str, *, runtime: ToolRuntime) -> str:
    """جستجو در اسناد آپلودشدهٔ کاربر و بازگرداندن متن با شماره صفحه به عنوان منبع."""
    store: DocumentStore = runtime.context["doc_store"]
    rows = await store.search(runtime.context["user_id"], query)
    if not rows:
        return "در اسناد تو چیزی با این موضوع پیدا نکردم."
    return "\n\n".join(
        f"از {r['name']} صفحهٔ {r['page']}:\n{r['snippet']}" for r in rows
    )


@tool
async def list_documents(*, runtime: ToolRuntime) -> str:
    """فهرست اسناد آپلودشدهٔ کاربر."""
    store: DocumentStore = runtime.context["doc_store"]
    rows = await store.list(runtime.context["user_id"])
    if not rows:
        return "هیچ سندی آپلود نکردی."
    return "\n".join(f"#{r['id']} {r['name']}" for r in rows)


def document_tools() -> list[BaseTool]:
    return [search_document, list_documents]
