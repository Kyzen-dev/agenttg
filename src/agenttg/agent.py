"""LangGraph agent core: create_agent + memory injection + summarization."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware
from langchain_core.messages import SystemMessage, ToolMessage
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
        context = request.runtime.context if request.runtime else {}
        persona = self._persona
        if context.get("persona_name") or context.get("persona_tone"):
            persona = type(self._persona)(
                name=context.get("persona_name") or self._persona.name,
                tone=context.get("persona_tone") or self._persona.tone,
            )
        prompt = build_system_prompt(
            persona, memories, now_text(), language=str(context.get("language") or "fa")
        )
        chat_id = context.get("chat_id")
        if chat_id is not None:
            prompt += (
                f"\n\nاطلاعات جلسه: chat_id={chat_id}، user_id={user_id}. "
                "برای ابزارهای telegram-actions همیشه requester_chat_id را برابر chat_id جلسه و requester_id را برابر user_id جلسه قرار بده؛ "
                "اگر کاربر گیرنده را با نام یا @username داد، اول resolve_recipient را صدا بزن و با chat_id برگشتی پیام بفرست؛ "
                "اگر resolve_recipient نتیجه نداد، از personal_search_contacts استفاده کن یا آیدی عددی بخواه. "
                "اگر یکی از شناسه‌ها صفر یا ناشناخته بود، قبل از اجرای اکشن حساس از کاربر بپرس."
            )
        request = request.override(system_message=SystemMessage(content=prompt))
        return await handler(request)


class ToolAccessMiddleware(AgentMiddleware):
    """ابزارهای MCP پرمخاطره (اکانت شخصی و اکشن‌های کراس‌چت) فقط برای مالک."""

    def __init__(self, admin_ids, restricted_tools) -> None:
        super().__init__()
        self._admin_ids = {int(i) for i in (admin_ids or [])}
        self._restricted = set(restricted_tools or [])

    async def awrap_tool_call(self, request, handler):
        tool_call = request.tool_call or {}
        name = tool_call.get("name", "")
        if name in self._restricted:
            context = getattr(request.runtime, "context", None) or {}
            user_id = int(context.get("user_id", 0) or 0)
            if user_id not in self._admin_ids:
                return ToolMessage(
                    content="⛔ این ابزار فقط برای مالک ربات مجاز است.",
                    tool_call_id=tool_call.get("id", ""),
                )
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
    mcp_tools = await load_mcp_tools(settings.mcp_servers)
    protected_tools = {
        tool.name
        for tool in mcp_tools
        if (tool.metadata or {}).get("mcp_server") in {"telegram-mcp", "telegram-actions"}
    }
    if protected_tools:
        middleware.append(ToolAccessMiddleware(settings.bot.admin_ids, protected_tools))
    return create_agent(
        model=model,
        tools=build_core_tools(
            settings, reminder_store, doc_store,
            utility_model=utility, youtube_summarizer=model,
        ) + mcp_tools,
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
    journal: Any = None
    user_state: dict[int, dict[str, Any]] = field(default_factory=dict)
    resources: list[Any] = field(default_factory=list)  # context managerهای باز (برای بستن در shutdown)
    chat_locks: dict[int, asyncio.Lock] = field(default_factory=dict)
    rate_limiter: RateLimiter = field(default_factory=RateLimiter)
    cost_limiter: RateLimiter = field(
        default_factory=lambda: RateLimiter(per_minute=2, per_hour=10, per_day=30)
    )
    credits: Any = None
    payments: Any = None
    support: Any = None
    growth: Any = None
    settings_store: Any = None
    voice_assets: Any = None
    usage_store: Any = None
    feedback: Any = None
    image_assets: Any = None
    vision_graph: Any = None
    model_graphs: dict[str, Any] = field(default_factory=dict)
    model_cache_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    inline_inflight: int = 0
    inline_tasks: dict[str, asyncio.Task] = field(default_factory=dict)
    model_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    voice_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def lock_for(self, chat_id: int) -> asyncio.Lock:
        """سریال‌سازی فراخوانی‌های graph روی یک چت (checkpoint مشترک)."""
        if chat_id not in self.chat_locks:
            self.chat_locks[chat_id] = asyncio.Lock()
        return self.chat_locks[chat_id]


def thread_id_for(chat_id: int) -> str:
    return f"chat-{chat_id}"
