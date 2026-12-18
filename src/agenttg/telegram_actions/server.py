"""First-party FastMCP server: Telegram actions with 3-tier safety + approvals + audit."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import httpx
from fastmcp import FastMCP
from telegram import (
    Bot,
    BotCommand,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    InputProfilePhotoStatic,
)
from telegram.constants import ReactionEmoji

from agenttg.config import Settings, load_env_file, load_settings
from agenttg.telegram_actions.aliases import AliasStore
from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.formatting import split_message, utf16_len
from agenttg.telegram_actions.idempotency import IdempotencyStore
from agenttg.telegram_actions.journal import MessageJournal

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 5_000_000
_BUTTON_URL_SCHEMES = ("http://", "https://", "tg://")
_PARSE_MODES = {"HTML", "MarkdownV2", ""}
_COMMAND_RE = re.compile(r"^[a-z0-9_]{1,32}$")
_CHAT_PERMISSION_KEYS = {
    "can_send_messages", "can_send_audios", "can_send_documents", "can_send_photos",
    "can_send_videos", "can_send_video_notes", "can_send_voice_notes", "can_send_polls",
    "can_send_other_messages", "can_add_web_page_previews", "can_change_info",
    "can_invite_users", "can_pin_messages", "can_manage_topics",
}


def actions_db_path(settings: Settings) -> Path:
    return Path(settings.db.sqlite_path).parent / "actions.db"


def approval_keyboard(approval_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ تأیید", callback_data=f"approve:{approval_id}"),
            InlineKeyboardButton("❌ رد", callback_data=f"deny:{approval_id}"),
        ]]
    )


def _normalize_parse_mode(parse_mode: str | None) -> str | None:
    mode = (parse_mode or "").strip()
    if mode not in _PARSE_MODES:
        raise ValueError("حالت قالب‌بندی نامعتبر است (HTML یا MarkdownV2).")
    return mode or None


def _validate_media_ref(value: str, field: str = "رسانه") -> str:
    """Allow only public http(s) URLs or Telegram file_id strings; local paths are rejected."""
    ref = str(value or "").strip()
    if not ref:
        raise ValueError(f"{field} خالی است.")
    if len(ref) > 1024:
        raise ValueError(f"{field} بیش از حد طولانی است.")
    low = ref.lower()
    if low.startswith(("http://", "https://")):
        return ref
    if (
        low.startswith(("file:", "ftp:", "data:", "javascript:"))
        or "\\" in ref
        or re.match(r"^[A-Za-z]:", ref)
        or ref.startswith(("/", "./", "../", "~"))
    ):
        raise ValueError(f"{field} باید لینک http(s) یا file_id تلگرام باشد؛ مسیر فایل محلی مجاز نیست.")
    if any(ch.isspace() for ch in ref):
        raise ValueError(f"{field} نامعتبر است.")
    return ref


def _build_keyboard(buttons) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    if isinstance(buttons, dict):
        rows = [[buttons]]
    elif isinstance(buttons, list) and buttons and isinstance(buttons[0], dict):
        rows = [[item] for item in buttons]
    elif isinstance(buttons, list):
        rows = buttons
    else:
        raise ValueError("ساختار دکمه‌ها نامعتبر است.")
    if len(rows) > 20:
        raise ValueError("تعداد ردیف‌های دکمه بیش از حد مجاز است.")
    keyboard: list[list[InlineKeyboardButton]] = []
    total = 0
    for row in rows:
        if not isinstance(row, list) or not row:
            raise ValueError("ساختار دکمه‌ها نامعتبر است.")
        kb_row: list[InlineKeyboardButton] = []
        for item in row:
            if not isinstance(item, dict):
                raise ValueError("هر دکمه باید دارای text و url یا callback_data باشد.")
            text = str(item.get("text", "")).strip()
            if not text or len(text) > 64:
                raise ValueError("متن دکمه باید بین ۱ تا ۶۴ کاراکتر باشد.")
            url = item.get("url")
            callback_data = item.get("callback_data")
            if url:
                url = str(url).strip()
                if not url.lower().startswith(_BUTTON_URL_SCHEMES):
                    raise ValueError("آدرس دکمه باید با http/https/tg شروع شود.")
                kb_row.append(InlineKeyboardButton(text, url=url))
            elif callback_data is not None:
                callback_data = str(callback_data)
                if len(callback_data.encode("utf-8")) > 64:
                    raise ValueError("callback_data حداکثر ۶۴ بایت است.")
                kb_row.append(InlineKeyboardButton(text, callback_data=callback_data))
            else:
                raise ValueError("دکمه باید url یا callback_data داشته باشد.")
            total += 1
            if total > 50:
                raise ValueError("تعداد دکمه‌ها بیش از حد مجاز است.")
        keyboard.append(kb_row)
    return InlineKeyboardMarkup(keyboard)


async def _download_photo(url: str) -> bytes:
    """Download a public image URL with SSRF validation, redirect re-checks, and size cap."""
    from agenttg.tools.fetch_url import validate_url as _validate

    current = url
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        for _ in range(4):
            await _validate(current)
            async with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        raise ValueError("ریدایرکت نامعتبر")
                    current = urljoin(current, location)
                    continue
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "")
                if not ctype.startswith("image/"):
                    raise ValueError("فایل دریافتی تصویر نیست")
                data = b""
                async for chunk in resp.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_PHOTO_BYTES:
                        raise ValueError("حجم تصویر بیش از حد مجاز است")
                return data
    raise ValueError("تعداد ریدایرکت بیش از حد")


class _ToolRateLimiter:
    """In-memory per-requester per-tool rate limiter (sliding 60s window)."""

    def __init__(self, per_minute: int = 30) -> None:
        self._limit = int(per_minute or 0)
        self._calls: dict[tuple[int, str], list[float]] = {}

    def allow(self, requester_id: int, action: str) -> bool:
        if self._limit <= 0:
            return True
        now = time.monotonic()
        key = (int(requester_id or 0), action)
        window = [t for t in self._calls.get(key, []) if now - t < 60]
        if len(window) >= self._limit:
            self._calls[key] = window
            return False
        window.append(now)
        self._calls[key] = window
        return True


async def build_server(
    settings: Settings,
    bot=None,
    journal=None,
    audit=None,
    approvals=None,
    *,
    rate_limit_per_minute: int = 30,
) -> FastMCP:
    bot = bot or Bot(settings.bot.token)
    db = actions_db_path(settings)
    journal = journal or MessageJournal(db)
    audit = audit or AuditLog(db)
    approvals = approvals or ApprovalManager(db)
    aliases = AliasStore(db)
    idempotency = IdempotencyStore(db)
    await journal.setup()
    await audit.setup()
    await approvals.setup()
    await aliases.setup()
    await idempotency.setup()
    await idempotency.prune()

    mcp = FastMCP("telegram-actions")
    admin_ids = settings.bot.admin_ids
    rate = _ToolRateLimiter(rate_limit_per_minute)

    def _rate_blocked(requester_id: int, action: str) -> str | None:
        if rate.allow(requester_id, action):
            return None
        return "⏳ تعداد درخواست‌های این ابزار زیاد است؛ لطفاً کمی بعد دوباره تلاش کن."

    async def _preflight(
        action: str,
        requester: int,
        target: str,
        dry_run: bool,
        summary: str,
        idempotency_key: str,
    ) -> str | None:
        blocked = _rate_blocked(requester, action)
        if blocked is not None:
            return blocked
        scoped_key = f"{requester}:{idempotency_key.strip()}" if idempotency_key and idempotency_key.strip() else ""
        if scoped_key and await idempotency.seen(scoped_key):
            return "⚠️ این اکشن قبلاً با همین کلید اجرا شده است (تکراری)."
        if dry_run:
            await audit.record(requester, action, target, "dry_run", params=summary)
            return f"🧪 پیش‌نمایش (dry-run): {summary or action}"
        return None

    async def _remember(action: str, requester: int, idempotency_key: str) -> None:
        if idempotency_key and idempotency_key.strip():
            await idempotency.remember(f"{requester}:{idempotency_key.strip()}", action)

    async def _sensitive(
        action: str,
        params: dict,
        run,
        *,
        dry_run: bool = False,
        summary: str = "",
        idempotency_key: str = "",
    ) -> str:
        requester = int(params.get("requester_id", 0) or 0)
        target = str(params.get("chat_id", ""))
        blocked = await _preflight(action, requester, target, dry_run, summary, idempotency_key)
        if blocked is not None:
            return blocked
        approval_id = await approvals.request(action, params, requester)
        notified = 0
        for admin_id in admin_ids:
            try:
                await bot.send_message(
                    admin_id,
                    "⚠️ درخواست اکشن حساس:\n"
                    f"{action}\n"
                    f"درخواست‌کننده: {requester}\n"
                    f"چت هدف: {params.get('target_label') or params.get('chat_id', '')} ({params.get('chat_id', '')})\n"
                    f"{json.dumps(params, ensure_ascii=False)}\n"
                    "این درخواست تا ۵ دقیقه معتبر است.",
                    reply_markup=approval_keyboard(approval_id),
                )
                notified += 1
            except Exception as exc:
                logger.warning("approval notification to %s failed: %s", admin_id, exc)
        if notified == 0:
            await audit.record(requester, action, target, "no_approver")
            return "⚠️ ارسال درخواست تأیید به مالک ممکن نشد."
        approved = await approvals.wait(approval_id, timeout=300)
        if not approved:
            status = await approvals.status(approval_id)
            outcome = "denied" if status == "denied" else "expired"
            await audit.record(requester, action, target, outcome)
            return "❌ اکشن توسط مالک رد شد." if outcome == "denied" else "⏱ زمان تأیید تمام شد."
        approver = await approvals.approver(approval_id)
        try:
            result = await run()
        except Exception as exc:
            logger.warning("sensitive action %s failed: %s", action, exc)
            await audit.record(requester, action, target, "failed")
            return f"⚠️ اجرای اکشن با خطا مواجه شد ({type(exc).__name__}). دسترسی ربات و شناسهٔ هدف را بررسی کن."
        await audit.record(requester, action, target, "done", approved_by=approver)
        await _remember(action, requester, idempotency_key)
        return result

    def _can_read(requester_id: int, requester_chat_id: int, chat_id: int) -> bool:
        """خواندن تاریخچه/اطلاعات هر چت فقط برای اعضای همان چت یا مالک."""
        if requester_id in admin_ids:
            return True
        return requester_chat_id != 0 and chat_id == requester_chat_id

    async def _send_text_chunks(
        chat_id: int,
        text: str,
        *,
        parse_mode: str | None = None,
        reply_to_message_id: int | None = None,
        reply_markup: InlineKeyboardMarkup | None = None,
    ):
        chunks = split_message(text)
        last = None
        for idx, chunk in enumerate(chunks):
            kwargs: dict = {}
            if parse_mode:
                kwargs["parse_mode"] = parse_mode
            if idx == 0 and reply_to_message_id:
                kwargs["reply_to_message_id"] = reply_to_message_id
            if idx == len(chunks) - 1 and reply_markup is not None:
                kwargs["reply_markup"] = reply_markup
            last = await bot.send_message(chat_id, chunk, **kwargs)
        return last

    async def _messaging(
        action: str,
        chat_id: int,
        requester_id: int,
        requester_chat_id: int,
        run,
        extra: dict | None = None,
        *,
        dry_run: bool = False,
        summary: str = "",
        idempotency_key: str = "",
    ) -> str:
        """ارسال به چت جاری آزاد است؛ چت دیگر/نامشخص = تأیید مالک."""
        requester = int(requester_id or 0)
        if chat_id == requester_chat_id and requester_chat_id != 0:
            blocked = await _preflight(
                action, requester, str(chat_id), dry_run, summary, idempotency_key
            )
            if blocked is not None:
                return blocked
            try:
                result = await run()
            except Exception as exc:
                logger.warning("action %s failed: %s", action, exc)
                await audit.record(requester, action, str(chat_id), "failed")
                return f"⚠️ اجرای اکشن با خطا مواجه شد ({type(exc).__name__}). دسترسی ربات و شناسهٔ هدف را بررسی کن."
            await audit.record(requester, action, str(chat_id), "done")
            await _remember(action, requester, idempotency_key)
            return result
        params = {
            "chat_id": chat_id,
            "requester_id": requester_id,
            "requester_chat_id": requester_chat_id,
            **(extra or {}),
        }
        return await _sensitive(
            "send_to_other_chat",
            params,
            run,
            dry_run=dry_run,
            summary=summary,
            idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def resolve_recipient(
        query: str,
        requester_id: int = 0,
        requester_chat_id: int = 0,
    ) -> dict:
        """تبدیل آیدی عددی یا @username یا نام عضو چت به شناسهٔ قابل ارسال."""
        blocked = _rate_blocked(requester_id, "resolve_recipient")
        if blocked:
            return {"error": blocked}
        value = (query or "").strip()
        if not value:
            return {"error": "شناسه یا نام خالی است."}
        if value.lstrip("-").isdigit():
            try:
                chat = await bot.get_chat(int(value))
                return {"chat_id": chat.id, "title": chat.title or "", "type": chat.type}
            except Exception as exc:
                return {"error": f"چت با این آیدی پیدا نشد: {type(exc).__name__}"}
        if value.startswith("@"):
            try:
                chat = await bot.get_chat(value)
                return {"chat_id": chat.id, "title": chat.title or "", "type": chat.type}
            except Exception:
                pass
        alias = await aliases.get(requester_id, value)
        if alias is not None:
            return {"chat_id": alias["chat_id"], "title": alias["title"], "alias": value}
        if not _can_read(requester_id, requester_chat_id, requester_chat_id):
            return {"error": "جستجوی نام فقط در چت جاری مجاز است."}
        candidates = await journal.search_users(requester_chat_id, value)
        if not candidates:
            return {
                "error": "عضوی با این نام در ژورنال چت پیدا نشد؛ آیدی عددی بده یا از personal_search_contacts استفاده کن."
            }
        return {"candidates": candidates}

    @mcp.tool
    async def search_chat_history(
        chat_id: int,
        query: str = "",
        hours: int = 24,
        limit: int = 20,
        requester_id: int = 0,
        requester_chat_id: int = 0,
    ) -> str:
        """جستجو در تاریخچهٔ ژورنال‌شدهٔ یک چت (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "search_chat_history")
        if blocked:
            return blocked
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return "⛔ دسترسی به تاریخچهٔ این چت مجاز نیست."
        rows = await journal.search(chat_id, query=query, hours=hours, limit=limit)
        if not rows:
            return "پیامی در ژورنال این چت ثبت نشده است."
        return "\n".join(f"[{r['user_name']}] {r['text']}" for r in rows)

    @mcp.tool
    async def chat_stats(chat_id: int, requester_id: int = 0, requester_chat_id: int = 0) -> dict:
        """آمار ۲۴ ساعت اخیر چت (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "chat_stats")
        if blocked:
            return {"error": blocked}
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return {"error": "⛔ دسترسی به آمار این چت مجاز نیست."}
        return await journal.stats_24h(chat_id)

    @mcp.tool
    async def get_chat_info(chat_id: int, requester_id: int = 0, requester_chat_id: int = 0) -> dict:
        """اطلاعات پایهٔ چت (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "get_chat_info")
        if blocked:
            return {"error": blocked}
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return {"error": "⛔ دسترسی به اطلاعات این چت مجاز نیست."}
        chat = await bot.get_chat(chat_id)
        return {"id": chat.id, "title": chat.title, "type": chat.type}

    @mcp.tool
    async def get_message(
        chat_id: int,
        message_id: int,
        requester_id: int = 0,
        requester_chat_id: int = 0,
    ) -> dict:
        """دریافت یک پیام ژورنال‌شده با شناسهٔ آن (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "get_message")
        if blocked:
            return {"error": blocked}
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return {"error": "⛔ دسترسی به این پیام مجاز نیست."}
        row = await journal.get_message(chat_id, message_id)
        if row is None:
            return {"error": "پیام در ژورنال چت پیدا نشد."}
        return row

    @mcp.tool
    async def get_recent_media(
        chat_id: int,
        limit: int = 10,
        requester_id: int = 0,
        requester_chat_id: int = 0,
    ) -> str:
        """فهرست رسانه‌های اخیر ژورنال‌شده در چت (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "get_recent_media")
        if blocked:
            return blocked
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return "⛔ دسترسی به رسانه‌های این چت مجاز نیست."
        rows = await journal.recent_media(chat_id, limit=max(1, min(int(limit or 10), 50)))
        if not rows:
            return "🖼 رسانه‌ای در ژورنال این چت ثبت نشده است."
        return "\n".join(
            f"[{r['user_name']}] {r['kind']}: {r['meta']} (پیام #{r['message_id']})"
            for r in rows
        )

    @mcp.tool
    async def get_chat_members(
        chat_id: int,
        limit: int = 20,
        requester_id: int = 0,
        requester_chat_id: int = 0,
    ) -> dict:
        """تعداد اعضا و فهرست ادمین‌های چت (فقط چت جاری یا برای مالک)."""
        blocked = _rate_blocked(requester_id, "get_chat_members")
        if blocked:
            return {"error": blocked}
        if not _can_read(requester_id, requester_chat_id, chat_id):
            return {"error": "⛔ دسترسی به اعضای این چت مجاز نیست."}
        count = await bot.get_chat_member_count(chat_id)
        admins_raw = await bot.get_chat_administrators(chat_id)
        admins = []
        for admin in list(admins_raw)[: max(1, min(int(limit or 20), 50))]:
            user = getattr(admin, "user", None)
            admins.append({
                "id": getattr(user, "id", 0),
                "username": getattr(user, "username", "") or "",
                "first_name": getattr(user, "first_name", "") or "",
                "status": getattr(admin, "status", "") or "",
            })
        return {"count": count, "admins": admins}

    @mcp.tool
    async def get_me(requester_id: int = 0) -> dict:
        """اطلاعات حساب ربات (شناسه و نام کاربری)."""
        blocked = _rate_blocked(requester_id, "get_me")
        if blocked:
            return {"error": blocked}
        me = await bot.get_me()
        return {"id": me.id, "username": me.username or "", "first_name": me.first_name or ""}

    @mcp.tool
    async def send_message(
        chat_id: int, text: str, requester_id: int = 0, requester_chat_id: int = 0,
        target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال پیام متنی به چت (با HTML و شکستن خودکار >۴۰۹۶). requester_chat_id همان چت جاری کاربر است؛ ارسال به چت دیگر تأیید لازم دارد."""
        try:
            body = (text or "").strip()
            if not body:
                raise ValueError("متن پیام خالی است.")
            mode = _normalize_parse_mode(parse_mode)
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            msg = await _send_text_chunks(chat_id, body, parse_mode=mode)
            return f"✅ ارسال شد (message_id={getattr(msg, 'message_id', '')})"

        return await _messaging(
            "send_message", chat_id, requester_id, requester_chat_id, run,
            extra={"text": text, "target_label": target_label},
            dry_run=dry_run, summary=f"ارسال پیام به چت {chat_id}: {body[:80]}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def send_with_buttons(
        chat_id: int, text: str, buttons: list = None, requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال پیام همراه با دکمه‌های شیشه‌ای. buttons = [[{"text":"...","url":"https://..."}]] یا callback_data (≤۶۴ بایت)."""
        try:
            body = (text or "").strip()
            if not body:
                raise ValueError("متن پیام خالی است.")
            mode = _normalize_parse_mode(parse_mode)
            keyboard = _build_keyboard(buttons or [])
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            msg = await _send_text_chunks(chat_id, body, parse_mode=mode, reply_markup=keyboard)
            return f"✅ ارسال شد (message_id={getattr(msg, 'message_id', '')})"

        return await _messaging(
            "send_with_buttons", chat_id, requester_id, requester_chat_id, run,
            extra={"text": text, "buttons": buttons, "target_label": target_label},
            dry_run=dry_run, summary=f"ارسال پیام دکمه‌دار به چت {chat_id}: {body[:80]}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def reply(
        chat_id: int, message_id: int, text: str, requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ریپلای روی یک پیام مشخص؛ هدف باید چت جاری باشد یا مالک تأیید کند."""
        try:
            body = (text or "").strip()
            if not body:
                raise ValueError("متن پیام خالی است.")
            mode = _normalize_parse_mode(parse_mode)
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            msg = await _send_text_chunks(chat_id, body, parse_mode=mode, reply_to_message_id=message_id)
            return f"✅ ریپلای شد (message_id={getattr(msg, 'message_id', '')})"

        return await _messaging(
            "reply",
            chat_id,
            requester_id,
            requester_chat_id,
            run,
            extra={"text": text, "message_id": message_id, "target_label": target_label},
            dry_run=dry_run, summary=f"ریپلای روی پیام {message_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def edit_message(
        chat_id: int, message_id: int, text: str, requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ویرایش متن یک پیام ارسالی؛ متن حداکثر ۴۰۹۶ واحد."""
        try:
            body = (text or "").strip()
            if not body:
                raise ValueError("متن پیام خالی است.")
            if utf16_len(body) > 4096:
                raise ValueError("متن ویرایش نباید بیشتر از ۴۰۹۶ کاراکتر باشد.")
            mode = _normalize_parse_mode(parse_mode)
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            await bot.edit_message_text(body, chat_id=chat_id, message_id=message_id, parse_mode=mode)
            return "✏️ پیام ویرایش شد."

        return await _messaging(
            "edit_message", chat_id, requester_id, requester_chat_id, run,
            extra={"text": text, "message_id": message_id, "target_label": target_label},
            dry_run=dry_run, summary=f"ویرایش پیام {message_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def copy_message(
        chat_id: int, from_chat_id: int, message_id: int, requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", caption: str = "",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """کپی یک پیام از چت مبدأ به چت مقصد."""
        async def run():
            copied = await bot.copy_message(chat_id, from_chat_id, message_id)
            return f"📋 پیام کپی شد (message_id={getattr(copied, 'message_id', '')})."

        return await _messaging(
            "copy_message", chat_id, requester_id, requester_chat_id, run,
            extra={"from_chat_id": from_chat_id, "message_id": message_id, "target_label": target_label},
            dry_run=dry_run, summary=f"کپی پیام {message_id} از {from_chat_id} به {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def react(
        chat_id: int,
        message_id: int,
        emoji: str = "👍",
        requester_id: int = 0,
        requester_chat_id: int = 0,
        dry_run: bool = False,
        idempotency_key: str = "",
    ) -> str:
        """ری‌اکشن ایموجی روی پیام؛ هدف باید چت جاری باشد یا مالک تأیید کند."""
        try:
            reaction = [ReactionEmoji(emoji)]
        except ValueError:
            return "⚠️ این ایموجی برای ری‌اکشن تلگرام مجاز نیست."

        async def run():
            await bot.set_message_reaction(chat_id, message_id, reaction=reaction)
            return "✅ ری‌اکشن ثبت شد."

        return await _messaging(
            "react",
            chat_id,
            requester_id,
            requester_chat_id,
            run,
            extra={"message_id": message_id, "emoji": emoji},
            dry_run=dry_run, summary=f"ری‌اکشن {emoji} روی پیام {message_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def send_poll(
        chat_id: int,
        question: str,
        options: list[str],
        requester_id: int = 0,
        requester_chat_id: int = 0,
        dry_run: bool = False,
        idempotency_key: str = "",
    ) -> str:
        """ایجاد نظرسنجی در چت؛ هدف باید چت جاری باشد یا مالک تأیید کند."""
        question = (question or "").strip()
        cleaned = [option.strip() for option in options if option and option.strip()]
        if not question:
            return "⚠️ سؤال نظرسنجی خالی است."
        if not 2 <= len(cleaned) <= 10:
            return "⚠️ نظرسنجی باید بین ۲ تا ۱۰ گزینه داشته باشد."

        async def run():
            await bot.send_poll(chat_id, question, cleaned)
            return "📊 نظرسنجی ارسال شد."

        return await _messaging(
            "send_poll",
            chat_id,
            requester_id,
            requester_chat_id,
            run,
            extra={"question": question, "options": cleaned},
            dry_run=dry_run, summary=f"نظرسنجی در چت {chat_id}: {question}", idempotency_key=idempotency_key,
        )

    async def _send_single_media(
        action: str, label: str, chat_id: int, ref_field: str, ref: str,
        caption: str, parse_mode: str, requester_id: int, requester_chat_id: int,
        target_label: str, dry_run: bool, idempotency_key: str, sender,
    ) -> str:
        try:
            media_ref = _validate_media_ref(ref, label)
            body = (caption or "").strip()
            if utf16_len(body) > 1024:
                raise ValueError("کپشن حداکثر ۱۰۲۴ کاراکتر است.")
            mode = _normalize_parse_mode(parse_mode) if body else None
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            await sender(chat_id, media_ref, caption=body or None, parse_mode=mode)
            return f"{ref_field} ارسال شد."

        return await _messaging(
            action, chat_id, requester_id, requester_chat_id, run,
            extra={"media": ref, "caption": body, "target_label": target_label},
            dry_run=dry_run, summary=f"{ref_field} به چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def send_photo(
        chat_id: int, photo: str, caption: str = "", requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال عکس با لینک http(s) یا file_id تلگرام (مسیر محلی مجاز نیست)."""
        return await _send_single_media(
            "send_photo", "عکس", chat_id, "🖼 عکس", photo, caption, parse_mode,
            requester_id, requester_chat_id, target_label, dry_run, idempotency_key,
            lambda cid, ref, **kw: bot.send_photo(cid, ref, **kw),
        )

    @mcp.tool
    async def send_file(
        chat_id: int, document: str, caption: str = "", requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال فایل/سند با لینک http(s) یا file_id تلگرام."""
        return await _send_single_media(
            "send_file", "فایل", chat_id, "📄 فایل", document, caption, parse_mode,
            requester_id, requester_chat_id, target_label, dry_run, idempotency_key,
            lambda cid, ref, **kw: bot.send_document(cid, ref, **kw),
        )

    @mcp.tool
    async def send_video(
        chat_id: int, video: str, caption: str = "", requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال ویدیو با لینک http(s) یا file_id تلگرام."""
        return await _send_single_media(
            "send_video", "ویدیو", chat_id, "🎬 ویدیو", video, caption, parse_mode,
            requester_id, requester_chat_id, target_label, dry_run, idempotency_key,
            lambda cid, ref, **kw: bot.send_video(cid, ref, **kw),
        )

    @mcp.tool
    async def send_voice(
        chat_id: int, voice: str, caption: str = "", requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال ویس با لینک http(s) یا file_id تلگرام."""
        return await _send_single_media(
            "send_voice", "ویس", chat_id, "🎙 ویس", voice, caption, parse_mode,
            requester_id, requester_chat_id, target_label, dry_run, idempotency_key,
            lambda cid, ref, **kw: bot.send_voice(cid, ref, **kw),
        )

    @mcp.tool
    async def send_audio(
        chat_id: int, audio: str, caption: str = "", requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "", parse_mode: str = "HTML",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال فایل صوتی با لینک http(s) یا file_id تلگرام."""
        return await _send_single_media(
            "send_audio", "صدا", chat_id, "🎵 صدا", audio, caption, parse_mode,
            requester_id, requester_chat_id, target_label, dry_run, idempotency_key,
            lambda cid, ref, **kw: bot.send_audio(cid, ref, **kw),
        )

    @mcp.tool
    async def send_album(
        chat_id: int, media: list[dict], requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال آلبوم ۲ تا ۱۰ رسانه. هر آیتم: {"type":"photo|video|document","media":"<url|file_id>","caption":"..."}"""
        try:
            if not isinstance(media, list) or not 2 <= len(media) <= 10:
                raise ValueError("آلبوم باید بین ۲ تا ۱۰ رسانه داشته باشد.")
            items = []
            classes = {"photo": InputMediaPhoto, "video": InputMediaVideo, "document": InputMediaDocument}
            for entry in media:
                if not isinstance(entry, dict):
                    raise ValueError("ساختار رسانه‌های آلبوم نامعتبر است.")
                kind = str(entry.get("type", "photo")).lower()
                if kind not in classes:
                    raise ValueError("نوع رسانه باید photo، video یا document باشد.")
                ref = _validate_media_ref(str(entry.get("media", "")), "رسانه")
                caption = str(entry.get("caption", "") or "").strip()
                if utf16_len(caption) > 1024:
                    raise ValueError("کپشن هر رسانه حداکثر ۱۰۲۴ کاراکتر است.")
                items.append(classes[kind](media=ref, caption=caption or None))
        except ValueError as exc:
            return f"⚠️ {exc}"

        async def run():
            sent = await bot.send_media_group(chat_id, items)
            ids = [getattr(m, "message_id", "") for m in sent]
            return f"🖼 آلبوم با {len(items)} رسانه ارسال شد (message_idها: {ids})."

        return await _messaging(
            "send_album", chat_id, requester_id, requester_chat_id, run,
            extra={"media": media, "target_label": target_label},
            dry_run=dry_run, summary=f"آلبوم {len(items)} رسانه‌ای به چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def send_location(
        chat_id: int, latitude: float, longitude: float, requester_id: int = 0,
        requester_chat_id: int = 0, target_label: str = "",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال موقعیت جغرافیایی (عرض -۹۰..۹۰، طول -۱۸۰..۱۸۰)."""
        try:
            lat = float(latitude)
            lon = float(longitude)
        except (TypeError, ValueError):
            return "⚠️ مختصات جغرافیایی نامعتبر است."
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            return "⚠️ مختصات جغرافیایی نامعتبر است."

        async def run():
            await bot.send_location(chat_id, lat, lon)
            return "📍 موقعیت ارسال شد."

        return await _messaging(
            "send_location", chat_id, requester_id, requester_chat_id, run,
            extra={"latitude": lat, "longitude": lon, "target_label": target_label},
            dry_run=dry_run, summary=f"موقعیت ({lat},{lon}) به چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def send_contact(
        chat_id: int, phone_number: str, first_name: str, last_name: str = "",
        requester_id: int = 0, requester_chat_id: int = 0, target_label: str = "",
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ارسال مخاطب (شماره تلفن و نام)."""
        phone = (phone_number or "").strip()
        first = (first_name or "").strip()
        last = (last_name or "").strip()
        if not phone or len(phone) > 32:
            return "⚠️ شمارهٔ تلفن نامعتبر است."
        if not first or len(first) > 64:
            return "⚠️ نام مخاطب نامعتبر است."
        if len(last) > 64:
            return "⚠️ نام خانوادگی بیش از حد طولانی است."

        async def run():
            await bot.send_contact(chat_id, phone, first, last or None)
            return "👤 مخاطب ارسال شد."

        return await _messaging(
            "send_contact", chat_id, requester_id, requester_chat_id, run,
            extra={"phone_number": phone, "first_name": first, "target_label": target_label},
            dry_run=dry_run, summary=f"ارسال مخاطب {first} به چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def pin_message(
        chat_id: int, message_id: int, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """پین پیام در چت — اکشن حساس، نیازمند تأیید مالک."""
        async def run():
            await bot.pin_chat_message(chat_id, message_id)
            return "📌 پیام پین شد."

        return await _sensitive(
            "pin_message",
            {"chat_id": chat_id, "message_id": message_id, "requester_id": requester_id, "requester_chat_id": requester_chat_id},
            run, dry_run=dry_run, summary=f"پین پیام {message_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def unpin_message(
        chat_id: int, message_id: int, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """برداشتن پین — اکشن حساس."""
        async def run():
            await bot.unpin_chat_message(chat_id, message_id)
            return "📌 پین برداشته شد."

        return await _sensitive(
            "unpin_message",
            {"chat_id": chat_id, "message_id": message_id, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"برداشتن پین پیام {message_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def delete_messages(
        chat_id: int, message_ids: list[int], requester_id: int = 0,
        requester_chat_id: int = 0, dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """حذف پیام(ها) — اکشن حساس، نیازمند تأیید مالک."""
        if not message_ids or len(message_ids) > 100:
            return "⚠️ فهرست پیام‌ها باید بین ۱ تا ۱۰۰ شناسه باشد."

        async def run():
            for mid in message_ids:
                await bot.delete_message(chat_id, mid)
            return f"🗑 {len(message_ids)} پیام حذف شد."

        return await _sensitive(
            "delete_messages",
            {"chat_id": chat_id, "message_ids": message_ids, "requester_id": requester_id, "requester_chat_id": requester_chat_id},
            run, dry_run=dry_run, summary=f"حذف {len(message_ids)} پیام از چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def forward_messages(
        chat_id: int, from_chat_id: int, message_ids: list[int], requester_id: int = 0,
        requester_chat_id: int = 0, dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """فوروارد پیام از چتی به چت دیگر — اکشن حساس."""
        if not message_ids or len(message_ids) > 100:
            return "⚠️ فهرست پیام‌ها باید بین ۱ تا ۱۰۰ شناسه باشد."

        async def run():
            await bot.forward_messages(chat_id, from_chat_id, message_ids)
            return "↪️ فوروارد انجام شد."

        return await _sensitive(
            "forward_messages",
            {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_ids": message_ids, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"فوروارد {len(message_ids)} پیام به چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_chat_title(
        chat_id: int, title: str, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تغییر عنوان گروه/کانال — اکشن حساس."""
        clean = (title or "").strip()
        if not clean or len(clean) > 128:
            return "⚠️ عنوان چت باید بین ۱ تا ۱۲۸ کاراکتر باشد."

        async def run():
            await bot.set_chat_title(chat_id, clean)
            return "✏️ عنوان تغییر کرد."

        return await _sensitive(
            "set_chat_title", {"chat_id": chat_id, "title": clean, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"تغییر عنوان چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_chat_description(
        chat_id: int, description: str, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تغییر توضیحات چت — اکشن حساس."""
        clean = (description or "").strip()
        if len(clean) > 255:
            return "⚠️ توضیحات چت حداکثر ۲۵۵ کاراکتر است."

        async def run():
            await bot.set_chat_description(chat_id, clean)
            return "✅ توضیحات چت تغییر کرد."

        return await _sensitive(
            "set_chat_description", {"chat_id": chat_id, "description": clean, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"تغییر توضیحات چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_chat_photo(
        chat_id: int, photo: str, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تغییر عکس چت از لینک عمومی http(s) — اکشن حساس."""
        ref = (photo or "").strip()
        if not ref.lower().startswith(("http://", "https://")):
            return "⚠️ عکس چت باید لینک عمومی http(s) باشد."

        async def run():
            data = await _download_photo(ref)
            await bot.set_chat_photo(chat_id, data)
            return "🖼 عکس چت تغییر کرد."

        return await _sensitive(
            "set_chat_photo", {"chat_id": chat_id, "photo": ref, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"تغییر عکس چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_chat_permissions(
        chat_id: int, permissions: dict, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تنظیم دسترسی‌های چت (کلیدهای can_send_messages و ... با مقدار true/false) — اکشن حساس."""
        if not isinstance(permissions, dict) or not permissions:
            return "⚠️ فهرست دسترسی‌ها خالی است."
        unknown = [key for key in permissions if key not in _CHAT_PERMISSION_KEYS]
        if unknown:
            return f"⚠️ کلید دسترسی ناشناخته: {unknown[0]}"
        if any(not isinstance(value, bool) for value in permissions.values()):
            return "⚠️ مقدار دسترسی‌ها باید true یا false باشد."

        async def run():
            await bot.set_chat_permissions(chat_id, ChatPermissions(**permissions))
            return "✅ دسترسی‌های چت تنظیم شد."

        return await _sensitive(
            "set_chat_permissions", {"chat_id": chat_id, "permissions": permissions, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"تنظیم دسترسی‌های چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def ban_member(
        chat_id: int, user_id: int, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """بن کاربر — اکشن حساس."""
        async def run():
            await bot.ban_chat_member(chat_id, user_id)
            return "🚫 کاربر بن شد."

        return await _sensitive(
            "ban_member", {"chat_id": chat_id, "user_id": user_id, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"بن کاربر {user_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def unban_member(
        chat_id: int, user_id: int, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """رفع بن — اکشن حساس."""
        async def run():
            await bot.unban_chat_member(chat_id, user_id)
            return "✅ رفع بن شد."

        return await _sensitive(
            "unban_member", {"chat_id": chat_id, "user_id": user_id, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"رفع بن کاربر {user_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def mute_member(
        chat_id: int, user_id: int, until_seconds: int = 3600, requester_id: int = 0,
        requester_chat_id: int = 0, dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """ساکت‌کردن کاربر تا مدت مشخص (ثانیه، حداکثر ۳۰ روز) — اکشن حساس."""
        try:
            seconds = int(until_seconds)
        except (TypeError, ValueError):
            return "⚠️ مدت سکوت نامعتبر است."
        if not 0 <= seconds <= 2_592_000:
            return "⚠️ مدت سکوت باید بین ۰ تا ۳۰ روز باشد."

        async def run():
            await bot.restrict_chat_member(
                chat_id, user_id, ChatPermissions(can_send_messages=False),
                until_date=seconds or None,
            )
            return "🔇 کاربر ساکت شد."

        return await _sensitive(
            "mute_member",
            {"chat_id": chat_id, "user_id": user_id, "until_seconds": seconds, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"ساکت‌کردن کاربر {user_id} در چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def create_invite_link(
        chat_id: int, name: str = "", expire_seconds: int = 0, member_limit: int = 0,
        requester_id: int = 0, requester_chat_id: int = 0, dry_run: bool = False,
        idempotency_key: str = "",
    ) -> str:
        """ساخت لینک دعوت جدید برای چت — اکشن حساس. expire_seconds ≤ ۳۱۶۲۲۴۰۰، member_limit ≤ ۹۹۹۹۹."""
        clean_name = (name or "").strip()
        if len(clean_name) > 32:
            return "⚠️ نام لینک حداکثر ۳۲ کاراکتر است."
        try:
            expire = int(expire_seconds or 0)
            limit = int(member_limit or 0)
        except (TypeError, ValueError):
            return "⚠️ مقادیر لینک دعوت نامعتبر است."
        if not 0 <= expire <= 31_622_400 or not 0 <= limit <= 99_999:
            return "⚠️ مقادیر انقضا یا سقف اعضا نامعتبر است."

        async def run():
            kwargs: dict = {}
            if clean_name:
                kwargs["name"] = clean_name
            if expire:
                kwargs["expire_date"] = int(time.time()) + expire
            if limit:
                kwargs["member_limit"] = limit
            link = await bot.create_chat_invite_link(chat_id, **kwargs)
            return f"🔗 لینک دعوت ساخته شد: {link.invite_link}"

        return await _sensitive(
            "create_invite_link",
            {"chat_id": chat_id, "name": clean_name, "expire_seconds": expire, "member_limit": limit, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"ساخت لینک دعوت برای چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def revoke_invite_link(
        chat_id: int, invite_link: str, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """باطل‌کردن لینک دعوت — اکشن حساس."""
        link = (invite_link or "").strip()
        if not link.lower().startswith(("https://t.me/", "http://t.me/")):
            return "⚠️ لینک دعوت نامعتبر است."

        async def run():
            await bot.revoke_chat_invite_link(chat_id, link)
            return "🔗 لینک دعوت باطل شد."

        return await _sensitive(
            "revoke_invite_link", {"chat_id": chat_id, "invite_link": link, "requester_id": requester_id},
            run, dry_run=dry_run, summary=f"باطل‌کردن لینک دعوت چت {chat_id}", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_bot_commands(
        commands: list[dict], requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تنظیم دستورهای منوی ربات: [{"command":"start","description":"شروع"}] — اکشن حساس."""
        if not isinstance(commands, list) or not 1 <= len(commands) <= 100:
            return "⚠️ فهرست دستورها باید بین ۱ تا ۱۰۰ مورد باشد."
        parsed: list[BotCommand] = []
        for item in commands:
            if not isinstance(item, dict):
                return "⚠️ ساختار دستور نامعتبر است."
            command = str(item.get("command", "")).strip().lower()
            description = str(item.get("description", "")).strip()
            if not _COMMAND_RE.match(command):
                return "⚠️ نام دستور فقط حروف کوچک انگلیسی، عدد و _ (حداکثر ۳۲) باشد."
            if not description or len(description) > 256:
                return "⚠️ توضیح دستور باید بین ۱ تا ۲۵۶ کاراکتر باشد."
            parsed.append(BotCommand(command, description))

        async def run():
            await bot.set_my_commands(parsed)
            return "⚙️ دستورهای ربات به‌روزرسانی شد."

        return await _sensitive(
            "set_bot_commands", {"requester_id": requester_id, "count": len(parsed)},
            run, dry_run=dry_run, summary=f"تنظیم {len(parsed)} دستور ربات", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_my_description(
        description: str, short: bool = False, requester_id: int = 0,
        requester_chat_id: int = 0, dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تنظیم توضیحات ربات (کوتاه ≤۱۲۰، کامل ≤۵۱۲ کاراکتر) — اکشن حساس."""
        clean = (description or "").strip()
        max_len = 120 if short else 512
        if not clean or len(clean) > max_len:
            return f"⚠️ توضیحات باید بین ۱ تا {max_len} کاراکتر باشد."

        async def run():
            if short:
                await bot.set_my_short_description(clean)
            else:
                await bot.set_my_description(clean)
            return "📝 توضیحات ربات به‌روزرسانی شد."

        return await _sensitive(
            "set_my_description", {"description": clean, "short": short, "requester_id": requester_id},
            run, dry_run=dry_run, summary="تنظیم توضیحات ربات", idempotency_key=idempotency_key,
        )

    @mcp.tool
    async def set_profile_photo(
        photo: str, requester_id: int = 0, requester_chat_id: int = 0,
        dry_run: bool = False, idempotency_key: str = "",
    ) -> str:
        """تنظیم عکس پروفایل ربات از لینک عمومی http(s) — اکشن حساس."""
        ref = (photo or "").strip()
        if not ref.lower().startswith(("http://", "https://")):
            return "⚠️ عکس پروفایل باید لینک عمومی http(s) باشد."

        async def run():
            data = await _download_photo(ref)
            await bot.set_my_profile_photo(InputProfilePhotoStatic(photo=data))
            return "🖼 عکس پروفایل ربات به‌روزرسانی شد."

        return await _sensitive(
            "set_profile_photo", {"photo": ref, "requester_id": requester_id},
            run, dry_run=dry_run, summary="تنظیم عکس پروفایل ربات", idempotency_key=idempotency_key,
        )

    return mcp


async def _amain() -> None:
    load_env_file()
    settings = load_settings(Path(os.environ.get("AGENTTG_CONFIG", "config.yaml")))
    mcp = await build_server(
        settings,
        rate_limit_per_minute=settings.telegram_actions.rate_limit_per_minute,
    )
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
