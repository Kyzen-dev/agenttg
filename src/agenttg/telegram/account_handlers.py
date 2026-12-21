"""حساب کاربر: پشتیبانی (/support) و خروجی داده‌ها (/export)."""
from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime

from agenttg.agent import Deps
from agenttg.telegram.auth import is_admin

logger = logging.getLogger(__name__)

_SUPPORT_MAX_CHARS = 1000


async def forward_support(deps: Deps, bot, user, text: str) -> str:
    """پیام پشتیبانی کاربر را برای همهٔ ادمین‌ها بفرست و پاسخ کاربر را برگردان."""
    message = (text or "").strip()
    if not message:
        return "📩 برای ارسال پیام به پشتیبانی بنویس: /support <متن پیام>"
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
        "aliases": [],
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
        for row in (await deps.docs.list(user_id))[:20]:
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
    if aliases is not None:
        try:
            data["aliases"] = await aliases.list(user_id)
        except Exception as exc:
            logger.debug("export aliases skipped: %s", exc)
    return data


async def send_user_export(deps: Deps, bot, chat_id: int, user_id: int, aliases=None) -> None:
    """خروجی داده‌های کاربر را به‌صورت فایل JSON در چت خصوصی بفرست (فراخواننده خصوصی‌بودن چت را چک کند)."""
    data = await build_user_export(deps, user_id, aliases=aliases)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    await bot.send_document(
        chat_id,
        document=io.BytesIO(payload),
        filename="agenttg-my-data.json",
        caption="📦 خروجی داده‌های تو: تنظیمات، حافظه‌ها، اعتبار، یادآورها، اسناد و صداها.",
    )
