"""LangGraph agent core: create_agent + memory injection + summarization."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware
from langchain_core.messages import SystemMessage
from langgraph.store.base import BaseStore

from agenttg.config import Settings
from agenttg.docs.store import DocumentStore, documents_db_path
from agenttg.mcp_client import load_mcp_tools
from agenttg.memory import MemoryStore
from agenttg.models_registry import build_main_model, build_utility_model
from agenttg.prompts import build_system_prompt
from agenttg.rate_limit import RateLimiter
from agenttg.reminders import ReminderStore, reminders_db_path
from agenttg.tools import build_core_tools
from agenttg.tools.datetime_tool import current_datetime_tool


class AgentContext(TypedDict):
    user_id: int
    chat_id: int
    user_name: str
    reminder_store: object


def now_text() -> str:
    return current_datetime_tool().invoke({})


class MemoryInjectionMiddleware(AgentMiddleware):
    """بازنویسی system prompt در هر فراخوانی مدل: پرسونا + حافظهٔ کاربر + زمان جاری."""

    def __init__(self, memory: MemoryStore, persona) -> None:
        super().__init__()
        self._memory = memory
        self._persona = persona

    async def awrap_model_call(self, request, handler):
        user_id = request.runtime.context.get("user_id", 0) if request.runtime else 0
        memories = await self._memory.injection_text(user_id)
        prompt = build_system_prompt(self._persona, memories, now_text())
        context = request.runtime.context if request.runtime else {}
        chat_id = context.get("chat_id")
        if chat_id is not None:
            prompt += (
                f"\n\nاطلاعات جلسه: chat_id={chat_id}، user_id={user_id}. "
                "برای ابزارهای telegram-actions همیشه requester_chat_id را برابر chat_id جلسه و requester_id را برابر user_id جلسه قرار بده؛ "
                "اگر یکی از آن‌ها صفر یا ناشناخته بود، قبل از اجرای اکشن حساس از کاربر بپرس."
            )
        request = request.override(system_message=SystemMessage(content=prompt))
        return await handler(request)


async def build_graph(
    settings: Settings,
    checkpointer,
    store: BaseStore,
    *,
    model=None,
    utility_model=None,
    summarize_messages: int = 30,
    keep_messages: int = 10,
):
    model = model or build_main_model(settings)
    utility = utility_model or build_utility_model(settings)
    memory = MemoryStore(store)
    reminder_store = ReminderStore(reminders_db_path(settings))
    await reminder_store.setup()
    doc_store = DocumentStore(documents_db_path(settings))
    await doc_store.setup()
    middleware = [
        SummarizationMiddleware(
            model=utility,
            trigger=("messages", summarize_messages),
            keep=("messages", keep_messages),
        ),
        MemoryInjectionMiddleware(memory, settings.persona),
    ]
    return create_agent(
        model=model,
        tools=build_core_tools(settings, reminder_store, doc_store) + await load_mcp_tools(settings.mcp_servers),
        middleware=middleware,
        checkpointer=checkpointer,
        store=store,
        context_schema=AgentContext,
    )


@dataclass
class Deps:
    settings: Settings
    graph: Any
    memory: MemoryStore
    checkpointer: Any
    store: BaseStore
    reminders: ReminderStore | None = None
    docs: DocumentStore | None = None
    user_state: dict[int, dict[str, Any]] = field(default_factory=dict)
    resources: list[Any] = field(default_factory=list)  # context managerهای باز (برای بستن در shutdown)
    chat_locks: dict[int, asyncio.Lock] = field(default_factory=dict)
    rate_limiter: RateLimiter = field(default_factory=RateLimiter)
    voice_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def lock_for(self, chat_id: int) -> asyncio.Lock:
        """سریال‌سازی فراخوانی‌های graph روی یک چت (checkpoint مشترک)."""
        if chat_id not in self.chat_locks:
            self.chat_locks[chat_id] = asyncio.Lock()
        return self.chat_locks[chat_id]


def thread_id_for(chat_id: int) -> str:
    return f"chat-{chat_id}"
