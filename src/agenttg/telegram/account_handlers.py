"""حساب کاربر: پشتیبانی (/support)، خروجی داده‌ها (/export) و حذف حساب (/delete_me)."""
from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from agenttg.agent import Deps
from agenttg.telegram.auth import is_admin

logger = logging.getLogger(__name__)

_SUPPORT_MAX_CHARS = 1000

DELETE_PROMPT_TEXT = (
    "🗑 حذف حساب و داده‌های من\n\n"
    "با تأیید، این موارد برای همیشه حذف می‌شوند و قابل بازگشت نیستند:\n"
    "• حافظه‌ها، اسناد، یادآورها و نام‌های مستعار\n"
    "• گفتگوهای خصوصی، تصاویر و فایل‌های صوتی تولیدشده\n"
    "• تیکت‌های پشتیبانی و پیام‌های آن‌ها\n"
    "• تنظیمات شخصی، ثبت کاربری برای Briefing و پیام‌های ژورنال‌شده در گروه‌ها\n\n"
    "موجودی اعتبارت صفر می‌شود؛ گردش مالی اعتبار، سفارش‌های پرداخت و رکورد مصرف کدهای هدیه/تخفیف برای حسابداری و جلوگیری از سوءاستفاده نگه داشته می‌شود.\n\n"
    "اگر مطمئنی، «تأیید حذف» را بزن."
)

DELETE_DONE_TEXT = (
    "✅ حساب و داده‌های تو حذف شد.\n"
    "هر وقت خواستی از نو شروع کنی، /start را بزن."
)


def _fa(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def delete_done_text(counts: dict) -> str:
    """متن تأیید حذف همراه با خلاصهٔ شمارش موارد پاک‌شده."""
    parts: list[str] = []
    if counts.get("memories"):
        parts.append(f"حافظه: {_fa(counts['memories'])}")
    if counts.get("documents"):
        parts.append(f"سند: {_fa(counts['documents'])}")
    if counts.get("reminders"):
        parts.append(f"یادآور: {_fa(counts['reminders'])}")
    if counts.get("voice_assets"):
        parts.append(f"صدا: {_fa(counts['voice_assets'])}")
    if counts.get("image_assets"):
        parts.append(f"تصویر: {_fa(counts['image_assets'])}")
    if counts.get("support_tickets"):
        parts.append(f"تیکت پشتیبانی: {_fa(counts['support_tickets'])}")
    if counts.get("threads"):
        parts.append(f"گفتگو: {_fa(counts['threads'])}")
    if not parts:
        return DELETE_DONE_TEXT
    return f"{DELETE_DONE_TEXT}\n\n🗑 حذف‌شده: " + " · ".join(parts)


async def forward_support(deps: Deps, bot, user, text: str) -> str:
    """پیام پشتیبانی کاربر را برای همهٔ ادمین‌ها بفرست و پاسخ کاربر را برگردان."""
    message = (text or "").strip()
    if not message:
        return (
            "📩 برای ارسال پیام به پشتیبانی بنویس: /support <متن پیام>\n"
            "برای حذف فوری حساب و داده‌هایت هم /delete در چت خصوصی در دسترس است."
        )
    if len(message) > _SUPPORT_MAX_CHARS:
        message = message[:_SUPPORT_MAX_CHARS] + "…"
    if not is_admin(deps.settings, user.id) and not deps.settings.bot.unlimited:
        allowed, retry_after = deps.rate_limiter.check(user.id)
        if not allowed:
            return f"⏳ کمی آرام‌تر! حدود {retry_after} ثانیه بعد دوباره پیام پشتیبانی بفرست."
    name = getattr(user, "full_name", None) or getattr(user, "first_name", "") or ""
    username = f"@{user.username}" if getattr(user, "username", None) else "—"
    admin_text = f"📩 پیام پشتیبانی\nاز: {name} ({username} · id={user.id})\n\n{message}"
    sent = 0
    for admin_id in deps.settings.bot.admin_ids:
        try:
            await bot.send_message(admin_id, admin_text)
            sent += 1
        except Exception as exc:  # یک ادمین در دسترس نیست؛ بقیه را امتحان کن
            logger.warning("support forward to admin %s failed: %s", admin_id, exc)
    if sent:
        return "✅ پیامت برای پشتیبانی فرستاده شد. اگر موضوع حذف داده است، رسیدن پیام کافی است و پیگیری می‌شود."
    return "⚠️ ارسال پیام ممکن نشد؛ کمی بعد دوباره تلاش کن."


async def build_user_export(deps: Deps, user_id: int, aliases=None) -> dict:
    """ساخت خروجی JSON از داده‌های کاربر (بدون مسیرهای داخلی فایل)."""
    data: dict = {
        "user_id": user_id,
        "exported_at": datetime.now(UTC).isoformat(),
        "settings": await deps.settings_store.get(user_id) if deps.settings_store is not None else {},
        "memories": [
            {
                "key": f.key,
                "text": f.text,
                "category": f.category,
                "created_at": f.created_at.isoformat(),
            }
            for f in await deps.memory.list_facts(user_id, limit=1000)
        ],
        "credits": {
            "balance": await deps.credits.balance(user_id) if deps.credits is not None else 0,
            "history": await deps.credits.history(user_id, 100) if deps.credits is not None else [],
        },
        "reminders": [],
        "documents": [],
        "voice_assets": [],
        "image_assets": [],
        "aliases": [],
        "support_tickets": [],
        "feedback": {},
        "usage_30d": {},
    }
    if deps.reminders is not None:
        data["reminders"] = [
            {
                "id": r.id,
                "text": r.text,
                "recurrence": r.recurrence,
                "enabled": r.enabled,
                "next_run_at_utc": r.next_run_at_utc,
            }
            for r in await deps.reminders.list_for_user(user_id)
        ]
    if deps.docs is not None:
        documents = []
        for row in (await deps.docs.list(user_id))[:50]:
            entry = {
                "id": row["id"],
                "name": row["name"],
                "created_at": row["created_at"],
                "chunks": row.get("chunks", 0),
                "text": "",
            }
            got = await deps.docs.get_text(row["id"], user_id, max_chars=20000)
            if got is not None:
                entry["text"] = got[1]
            documents.append(entry)
        data["documents"] = documents
    if deps.voice_assets is not None:
        data["voice_assets"] = [
            {
                "id": r["id"],
                "text": r["text"],
                "model": r["model"],
                "voice": r["voice"],
                "duration": r["duration"],
                "size": r["size"],
                "created": r["created"],
            }
            for r in await deps.voice_assets.list(user_id, limit=100)
        ]
    image_assets = getattr(deps, "image_assets", None)
    if image_assets is not None:
        data["image_assets"] = [
            {
                "id": r["id"],
                "prompt": r["prompt"],
                "genre": r["genre"],
                "light": r["light"],
                "aspect": r["aspect"],
                "kind": r["kind"],
                "created": r["created"],
            }
            for r in await image_assets.list(user_id, limit=100)
        ]
    feedback = getattr(deps, "feedback", None)
    if feedback is not None and hasattr(feedback, "user_counts"):
        try:
            data["feedback"] = await feedback.user_counts(user_id, 3650)
        except Exception as exc:
            logger.debug("export feedback skipped: %s", exc)
    usage_store = getattr(deps, "usage_store", None)
    if usage_store is not None and hasattr(usage_store, "user_summary"):
        try:
            data["usage_30d"] = await usage_store.user_summary(user_id, 30)
        except Exception as exc:
            logger.debug("export usage skipped: %s", exc)
    if aliases is not None:
        try:
            data["aliases"] = await aliases.list(user_id)
        except Exception as exc:
            logger.debug("export aliases skipped: %s", exc)
    support = getattr(deps, "support", None)
    if support is not None and hasattr(support, "list_for_user"):
        try:
            tickets = []
            for ticket in await support.list_for_user(user_id, limit=50):
                messages = []
                if hasattr(support, "list_messages"):
                    try:
                        for row in await support.list_messages(int(ticket["id"]), limit=100):
                            messages.append(
                                {
                                    "sender": row.get("sender"),
                                    "body": row.get("body"),
                                    "ts": row.get("ts"),
                                }
                            )
                    except Exception as exc:
                        logger.debug("export ticket messages skipped: %s", exc)
                tickets.append(
                    {
                        "id": ticket.get("id"),
                        "status": ticket.get("status"),
                        "created_at": ticket.get("created_at"),
                        "updated_at": ticket.get("updated_at"),
                        "closed_at": ticket.get("closed_at"),
                        "last_message": ticket.get("last_message"),
                        "messages": messages,
                    }
                )
            data["support_tickets"] = tickets
        except Exception as exc:
            logger.debug("export support tickets skipped: %s", exc)
    return data


async def _existing_thread_ids(deps: Deps, user_id: int) -> list[str]:
    """شناسهٔ گفتگوهای خصوصی کاربر (شامل نسخه‌های /new و inline) برای حذف."""
    candidates = sorted({f"chat-{user_id}", f"inline-{user_id}"})
    path = Path(deps.settings.db.sqlite_path)
    if not path.exists():
        return candidates
    try:
        async with aiosqlite.connect(f"file:{path}?mode=ro", uri=True, timeout=10) as db:
            async with db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='checkpoints'"
            ) as cur:
                if not await cur.fetchone():
                    return candidates
            async with db.execute(
                "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id IN (?, ?) "
                "OR thread_id LIKE ? OR thread_id LIKE ?",
                (
                    f"chat-{user_id}",
                    f"inline-{user_id}",
                    f"chat-{user_id}-%",
                    f"inline-{user_id}-%",
                ),
            ) as cur:
                rows = await cur.fetchall()
        return sorted({str(row[0]) for row in rows})
    except Exception as exc:
        logger.debug("thread lookup failed for %s: %s", user_id, exc)
        return candidates


async def _delete_private_threads(deps: Deps, user_id: int) -> int:
    checkpointer = getattr(deps, "checkpointer", None)
    if checkpointer is None or not hasattr(checkpointer, "adelete_thread"):
        return 0
    deleted = 0
    for thread_id in await _existing_thread_ids(deps, user_id):
        try:
            await checkpointer.adelete_thread(thread_id)
            deleted += 1
        except Exception as exc:
            logger.warning("thread delete failed for %s (%s): %s", user_id, thread_id, exc)
    return deleted


async def _delete_journal_messages(deps: Deps, user_id: int) -> int:
    """حذف پیام‌های ژورنال‌شدهٔ کاربر در گروه‌ها از actions.db (در صورت وجود جدول)."""
    journal = getattr(deps, "journal", None)
    if journal is not None and hasattr(journal, "delete_user_messages"):
        try:
            return int(await journal.delete_user_messages(user_id))
        except Exception as exc:
            logger.debug("journal delete via deps failed: %s", exc)
    path = Path(deps.settings.db.sqlite_path).parent / "actions.db"
    if not path.exists():
        return 0
    try:
        async with aiosqlite.connect(path, timeout=10) as db:
            cur = await db.execute("DELETE FROM messages WHERE user_id=?", (int(user_id),))
            await db.commit()
            return int(cur.rowcount or 0)
    except Exception as exc:
        logger.debug("journal delete failed for %s: %s", user_id, exc)
        return 0


async def erase_user_data(
    deps: Deps, user_id: int, *, aliases=None, ledger_reason: str = "admin:wipe"
) -> dict:
    """حذف کامل داده‌های محتوایی یک کاربر در همهٔ انبارها.

    گردش اعتبار (ledger) برای حسابداری و جلوگیری از اعتبار هدیهٔ تکراری نگه داشته می‌شود،
    ولی موجودی کاربر صفر می‌شود. خروجی: شمارش حذف‌شده‌ها به تفکیک بخش.
    """
    counts = {
        "memories": 0,
        "documents": 0,
        "reminders": 0,
        "voice_assets": 0,
        "image_assets": 0,
        "aliases": 0,
        "support_tickets": 0,
        "feedback": 0,
        "usage_rows": 0,
        "journal_messages": 0,
        "threads": 0,
        "settings": False,
        "credits_zeroed": False,
    }
    if deps.memory is not None and hasattr(deps.memory, "clear"):
        counts["memories"] = await deps.memory.clear(user_id)
    if deps.docs is not None:
        if hasattr(deps.docs, "delete_all"):
            counts["documents"] = await deps.docs.delete_all(user_id)
        else:
            for row in await deps.docs.list(user_id):
                if await deps.docs.delete(row["id"], user_id):
                    counts["documents"] += 1
    if deps.reminders is not None:
        if hasattr(deps.reminders, "delete_all"):
            counts["reminders"] = await deps.reminders.delete_all(user_id)
        else:
            for reminder in await deps.reminders.list_for_user(user_id):
                if await deps.reminders.cancel(reminder.id, user_id):
                    counts["reminders"] += 1
    voice_assets = getattr(deps, "voice_assets", None)
    if voice_assets is not None:
        if hasattr(voice_assets, "delete_all"):
            counts["voice_assets"] = await voice_assets.delete_all(user_id)
        else:
            for row in await voice_assets.list(user_id, limit=1000):
                if await voice_assets.delete(user_id, row["id"]):
                    counts["voice_assets"] += 1
    image_assets = getattr(deps, "image_assets", None)
    if image_assets is not None:
        if hasattr(image_assets, "delete_all"):
            counts["image_assets"] = await image_assets.delete_all(user_id)
        else:
            for row in await image_assets.list(user_id, limit=1000):
                if await image_assets.delete(user_id, row["id"]):
                    counts["image_assets"] += 1
    if aliases is not None:
        try:
            for row in await aliases.list(user_id):
                if await aliases.delete(user_id, row["alias"]):
                    counts["aliases"] += 1
        except Exception as exc:
            logger.debug("erase aliases skipped: %s", exc)
    support = getattr(deps, "support", None)
    if support is not None and hasattr(support, "delete_user"):
        counts["support_tickets"] = await support.delete_user(user_id)
    feedback = getattr(deps, "feedback", None)
    if feedback is not None and hasattr(feedback, "delete_user"):
        counts["feedback"] = await feedback.delete_user(user_id)
    usage_store = getattr(deps, "usage_store", None)
    if usage_store is not None and hasattr(usage_store, "delete_user"):
        counts["usage_rows"] = await usage_store.delete_user(user_id)
    if deps.settings_store is not None:
        counts["settings"] = await deps.settings_store.delete_user(user_id)
    if deps.credits is not None:
        balance = await deps.credits.balance(user_id)
        if balance:
            await deps.credits.add(user_id, -balance, ledger_reason)
            counts["credits_zeroed"] = True
    counts["journal_messages"] = await _delete_journal_messages(deps, user_id)
    counts["threads"] = await _delete_private_threads(deps, user_id)
    deps.user_state.pop(user_id, None)
    return counts


async def send_user_export(deps: Deps, bot, chat_id: int, user_id: int, aliases=None) -> None:
    """خروجی داده‌های کاربر را به‌صورت فایل JSON در چت خصوصی بفرست (فراخواننده خصوصی‌بودن چت را چک کند)."""
    data = await build_user_export(deps, user_id, aliases=aliases)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    await bot.send_document(
        chat_id,
        document=io.BytesIO(payload),
        filename="agenttg-my-data.json",
        caption="📦 خروجی داده‌های تو: تنظیمات، حافظه‌ها، اعتبار، یادآورها، اسناد، صداها، تصاویر و خلاصهٔ مصرف.",
    )
