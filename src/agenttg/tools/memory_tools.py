"""Long-term memory tools (remember/forget) with per-user runtime context."""
from __future__ import annotations

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool

from agenttg.memory import MemoryStore


@tool
async def remember(fact: str, category: str = "عمومی", *, runtime: ToolRuntime) -> str:
    """یک واقعیت ماندگار دربارهٔ کاربر (نام، ترجیحات، پروژه‌ها، تصمیم‌ها) را در حافظهٔ بلندمدت ذخیره کن. دسته‌بندی پیش‌فرض: عمومی."""
    user_id = runtime.context.get("user_id", 0)
    await MemoryStore(runtime.store).remember(user_id, fact, category)
    return "✅ در حافظه ذخیره شد."


@tool
async def forget(text_prefix: str, *, runtime: ToolRuntime) -> str:
    """یک واقعیت از حافظهٔ بلندمدت کاربر را با چند کلمهٔ ابتدای متنش حذف کن."""
    user_id = runtime.context.get("user_id", 0)
    removed = await MemoryStore(runtime.store).forget(user_id, text_prefix)
    return "🗑 حذف شد." if removed else "چیزی با این مشخصات در حافظه نبود."


def memory_tools() -> list[BaseTool]:
    return [remember, forget]
