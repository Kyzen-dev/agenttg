"""First-party FastMCP server: Telegram actions with 3-tier safety + approvals + audit."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from fastmcp import FastMCP
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ReactionEmoji

from agenttg.config import Settings, load_env_file, load_settings
from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.journal import MessageJournal

logger = logging.getLogger(__name__)


def actions_db_path(settings: Settings) -> Path:
    return Path(settings.db.sqlite_path).parent / "actions.db"


def approval_keyboard(approval_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ تأیید", callback_data=f"approve:{approval_id}"),
            InlineKeyboardButton("❌ رد", callback_data=f"deny:{approval_id}"),
        ]]
    )


async def build_server(settings: Settings, bot=None, journal=None, audit=None, approvals=None) -> FastMCP:
    bot = bot or Bot(settings.bot.token)
    db = actions_db_path(settings)
    journal = journal or MessageJournal(db)
    audit = audit or AuditLog(db)
    approvals = approvals or ApprovalManager(db)
    await journal.setup()
    await audit.setup()
    await approvals.setup()

    mcp = FastMCP("telegram-actions")
    admin_ids = settings.bot.admin_ids

    async def _sensitive(action: str, params: dict, run) -> str:
        requester = int(params.get("requester_id", 0) or 0)
        approval_id = await approvals.request(action, params, requester)
        for admin_id in admin_ids:
            await bot.send_message(
                admin_id,
                "⚠️ درخواست اکشن حساس:\n"
                f"{action}\n"
                f"درخواست‌کننده: {requester}\n"
                f"چت هدف: {params.get('chat_id', '')}\n"
                f"{json.dumps(params, ensure_ascii=False)}",
                reply_markup=approval_keyboard(approval_id),
            )
        approved = await approvals.wait(approval_id, timeout=120)
        if not approved:
            await audit.record(requester, action, str(params.get("chat_id", "")), "denied_or_expired")
            return "❌ اکشن رد شد یا منقضی شد."
        try:
            result = await run()
        except Exception as exc:
            logger.warning("sensitive action %s failed: %s", action, exc)
            await audit.record(requester, action, str(params.get("chat_id", "")), "failed")
            return f"⚠️ اجرای اکشن با خطا مواجه شد ({type(exc).__name__}). دسترسی ربات و شناسهٔ هدف را بررسی کن."
        await audit.record(requester, action, str(params.get("chat_id", "")), "done", approved_by=requester)
        return result

    async def _messaging(action: str, chat_id: int, requester_id: int, requester_chat_id: int, run) -> str:
        """ارسال به چت جاری آزاد است؛ چت دیگر/نامشخص = تأیید مالک."""
        if chat_id == requester_chat_id and requester_chat_id != 0:
            result = await run()
            await audit.record(requester_id, action, str(chat_id), "done")
            return result
        return await _sensitive(
            "send_to_other_chat",
            {"chat_id": chat_id, "requester_id": requester_id, "requester_chat_id": requester_chat_id},
            run,
        )

    @mcp.tool
    async def search_chat_history(chat_id: int, query: str = "", hours: int = 24, limit: int = 20) -> str:
        """جستجو در تاریخچهٔ ژورنال‌شدهٔ یک چت (برای خلاصه‌سازی و پاسخ به «چه خبر؟»)."""
        rows = await journal.search(chat_id, query=query, hours=hours, limit=limit)
        if not rows:
            return "پیامی در ژورنال این چت ثبت نشده است."
        return "\n".join(f"[{r['user_name']}] {r['text']}" for r in rows)

    @mcp.tool
    async def chat_stats(chat_id: int) -> dict:
        """آمار ۲۴ ساعت اخیر چت: تعداد پیام، کاربران فعال، فعال‌ترین کاربران."""
        return await journal.stats_24h(chat_id)

    @mcp.tool
    async def get_chat_info(chat_id: int) -> dict:
        """اطلاعات پایهٔ چت (عنوان، نوع)."""
        chat = await bot.get_chat(chat_id)
        return {"id": chat.id, "title": chat.title, "type": chat.type}

    @mcp.tool
    async def send_message(chat_id: int, text: str, requester_id: int = 0, requester_chat_id: int = 0) -> str:
        """ارسال پیام متنی به چت. requester_chat_id همان چت جاری کاربر است؛ ارسال به چت دیگر تأیید لازم دارد."""
        async def run():
            msg = await bot.send_message(chat_id, text)
            return f"✅ ارسال شد (message_id={msg.message_id})"

        return await _messaging("send_message", chat_id, requester_id, requester_chat_id, run)

    @mcp.tool
    async def reply(chat_id: int, message_id: int, text: str, requester_id: int = 0, requester_chat_id: int = 0) -> str:
        """ریپلای روی یک پیام مشخص؛ هدف باید چت جاری باشد یا مالک تأیید کند."""
        async def run():
            msg = await bot.send_message(chat_id, text, reply_to_message_id=message_id)
            return f"✅ ریپلای شد (message_id={msg.message_id})"

        return await _messaging("reply", chat_id, requester_id, requester_chat_id, run)

    @mcp.tool
    async def react(chat_id: int, message_id: int, emoji: str = "👍", requester_id: int = 0) -> str:
        """ری‌اکشن ایموجی روی پیام."""
        await bot.set_message_reaction(chat_id, message_id, reaction=[ReactionEmoji(emoji=emoji)])
        await audit.record(requester_id, "react", str(chat_id), "done")
        return "✅ ری‌اکشن ثبت شد."

    @mcp.tool
    async def send_poll(chat_id: int, question: str, options: list[str], requester_id: int = 0) -> str:
        """ایجاد نظرسنجی در چت."""
        await bot.send_poll(chat_id, question, options)
        await audit.record(requester_id, "send_poll", str(chat_id), "done")
        return "📊 نظرسنجی ارسال شد."

    @mcp.tool
    async def pin_message(chat_id: int, message_id: int, requester_id: int = 0, requester_chat_id: int = 0) -> str:
        """پین پیام در چت — اکشن حساس، نیازمند تأیید مالک."""
        async def run():
            await bot.pin_chat_message(chat_id, message_id)
            return "📌 پیام پین شد."

        return await _sensitive("pin_message", {"chat_id": chat_id, "message_id": message_id, "requester_id": requester_id, "requester_chat_id": requester_chat_id}, run)

    @mcp.tool
    async def unpin_message(chat_id: int, message_id: int, requester_id: int = 0) -> str:
        """برداشتن پین — اکشن حساس."""
        async def run():
            await bot.unpin_chat_message(chat_id, message_id)
            return "📌 پین برداشته شد."

        return await _sensitive("unpin_message", {"chat_id": chat_id, "message_id": message_id, "requester_id": requester_id}, run)

    @mcp.tool
    async def delete_messages(chat_id: int, message_ids: list[int], requester_id: int = 0, requester_chat_id: int = 0) -> str:
        """حذف پیام(ها) — اکشن حساس، نیازمند تأیید مالک."""
        async def run():
            for mid in message_ids:
                await bot.delete_message(chat_id, mid)
            return f"🗑 {len(message_ids)} پیام حذف شد."

        return await _sensitive("delete_messages", {"chat_id": chat_id, "message_ids": message_ids, "requester_id": requester_id, "requester_chat_id": requester_chat_id}, run)

    @mcp.tool
    async def forward_messages(chat_id: int, from_chat_id: int, message_ids: list[int], requester_id: int = 0) -> str:
        """فوروارد پیام از چتی به چت دیگر — اکشن حساس."""
        async def run():
            await bot.forward_messages(chat_id, from_chat_id, message_ids)
            return "↪️ فوروارد انجام شد."

        return await _sensitive(
            "forward_messages", {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_ids": message_ids, "requester_id": requester_id}, run
        )

    @mcp.tool
    async def set_chat_title(chat_id: int, title: str, requester_id: int = 0) -> str:
        """تغییر عنوان گروه/کانال — اکشن حساس."""
        async def run():
            await bot.set_chat_title(chat_id, title)
            return "✏️ عنوان تغییر کرد."

        return await _sensitive("set_chat_title", {"chat_id": chat_id, "title": title, "requester_id": requester_id}, run)

    @mcp.tool
    async def ban_member(chat_id: int, user_id: int, requester_id: int = 0) -> str:
        """بن کاربر — اکشن حساس."""
        async def run():
            await bot.ban_chat_member(chat_id, user_id)
            return "🚫 کاربر بن شد."

        return await _sensitive("ban_member", {"chat_id": chat_id, "user_id": user_id, "requester_id": requester_id}, run)

    @mcp.tool
    async def unban_member(chat_id: int, user_id: int, requester_id: int = 0) -> str:
        """رفع بن — اکشن حساس."""
        async def run():
            await bot.unban_chat_member(chat_id, user_id)
            return "✅ رفع بن شد."

        return await _sensitive("unban_member", {"chat_id": chat_id, "user_id": user_id, "requester_id": requester_id}, run)

    return mcp


async def _amain() -> None:
    load_env_file()
    settings = load_settings(Path(os.environ.get("AGENTTG_CONFIG", "config.yaml")))
    mcp = await build_server(settings)
    transport = os.environ.get("TG_ACTIONS_TRANSPORT", "stdio")
    if transport == "http":
        await mcp.run_async(transport="streamable-http", host="127.0.0.1", port=int(os.environ.get("TG_ACTIONS_PORT", "8765")))
    else:
        await mcp.run_async()


def main() -> None:
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
