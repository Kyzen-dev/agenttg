"""Reminder tools available to the agent."""
from __future__ import annotations

from datetime import UTC, datetime

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool

from agenttg.reminders import ReminderStore


@tool
async def create_reminder(text: str, run_at_iso: str, recurrence: str = "once", *, runtime: ToolRuntime) -> str:
    """یک یادآور بساز. run_at_iso زمان اجرا به ISO 8601 (مثل 2026-12-01T09:00:00+03:30) و recurrence یکی از once/daily/weekly است."""
    store: ReminderStore = runtime.context["reminder_store"]
    when = datetime.fromisoformat(run_at_iso)
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    reminder_id = await store.add(
        runtime.context["user_id"],
        runtime.context.get("chat_id", runtime.context["user_id"]),
        text,
        when.timestamp(),
        recurrence,
    )
    return f"✅ یادآور «{text}» با شناسهٔ {reminder_id} ثبت و برای {run_at_iso} تنظیم شد."


@tool
async def list_reminders(*, runtime: ToolRuntime) -> str:
    """فهرست یادآورهای فعال کاربر را نشان بده."""
    store: ReminderStore = runtime.context["reminder_store"]
    rows = [r for r in await store.list_for_user(runtime.context["user_id"]) if r.enabled]
    if not rows:
        return "هیچ یادآور فعالی نداری."
    return "\n".join(f"#{r.id} {r.text} ({r.recurrence})" for r in rows)


def reminder_tools() -> list[BaseTool]:
    return [create_reminder, list_reminders]
