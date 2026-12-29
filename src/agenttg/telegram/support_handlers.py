"""Support ticket flows: user /support, staff notifications, replies, callbacks, audit."""
from __future__ import annotations

import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.auth import is_staff
from agenttg.telegram.keyboards import back_row
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)

_CANCEL_TOKENS = frozenset({"لغو", "انصراف", "cancel", "/cancel"})
_MAX_MESSAGE_CHARS = 1000
_MAX_VIEW_CHARS = 3800
STATUS_LABELS = {
    "open": "باز",
    "pending": "پاسخ داده‌شده",
    "closed": "بسته",
}


def _fa(n) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _clip(text: str, limit: int) -> str:
    value = str(text or "")
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)] + "…"


def _panel_back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


def _staff_back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎫 تیکت‌ها", callback_data="admin:tickets")],
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


async def _audit(deps: Deps, actor_id: int, action: str, target, params: str = "") -> None:
    try:
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        await audit.record(actor_id, action, str(target), "done", params=params)
    except Exception as exc:
        logger.debug("support audit record failed: %s", exc)


def _rate_limited(deps: Deps, user_id: int) -> str | None:
    if is_staff(deps.settings, user_id) or deps.settings.bot.unlimited:
        return None
    check = getattr(deps, "rate_limiter", None)
    if check is None:
        return None
    try:
        allowed, retry_after = check.check(user_id)
    except Exception:
        return None
    if allowed:
        return None
    seconds = _fa(int(round(float(retry_after))))
    return f"⏳ کمی آرام‌تر! حدود {seconds} ثانیه بعد دوباره پیام پشتیبانی بفرست."


async def support_prompt(deps: Deps, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    """فعال‌سازی حالت انتظار پیام پشتیبانی با راهنمای فارسی."""
    deps.user_state.setdefault(int(uid), {})["awaiting_support_message"] = True
    text = (
        "📩 پشتیبانی\n\n"
        "متن پیامت را بنویس؛ /cancel برای انصراف.\n"
        "پاسخ تیم پشتیبانی همین‌جا در چت برایت فرستاده می‌شود."
    )
    return text, InlineKeyboardMarkup([back_row()])


def ticket_keyboard(ticket: dict, *, include_panel: bool = False) -> InlineKeyboardMarkup:
    tid = int(ticket["id"])
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("👁 مشاهده", callback_data=f"admin:ticket:view:{tid}"),
        ]
    ]
    if (ticket.get("status") or "open") == "closed":
        rows.append(
            [InlineKeyboardButton("🔓 بازکردن تیکت", callback_data=f"admin:ticket:reopen:{tid}")]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(
                    "✍️ پاسخ", callback_data=f"admin:ticket:reply:{tid}"
                ),
                InlineKeyboardButton(
                    "🔒 بستن", callback_data=f"admin:ticket:close:{tid}"
                ),
            ]
        )
    if include_panel:
        rows.append(
            [
                InlineKeyboardButton("🎫 تیکت‌ها", callback_data="admin:tickets"),
                InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
            ]
        )
        rows.append(back_row())
    return InlineKeyboardMarkup(rows)


async def notify_staff_new_ticket(
    deps: Deps,
    bot,
    ticket: dict,
    body: str,
    user=None,
    *,
    header: str = "📩 پیام پشتیبانی تازه",
) -> int:
    """اطلاع‌رسانی کارت تیکت به همهٔ ادمین‌ها و پشتیبان‌ها؛ خطای هر نفر مانع بقیه نیست."""
    uid = int(ticket["user_id"])
    name = ""
    username = ""
    if user is not None:
        name = getattr(user, "full_name", None) or getattr(user, "first_name", "") or ""
        raw_username = getattr(user, "username", None)
        username = f"@{raw_username}" if raw_username else ""
    store = getattr(deps, "settings_store", None)
    if store is not None and hasattr(store, "get_known_user"):
        try:
            known = await store.get_known_user(uid)
        except Exception:
            known = None
        if known:
            if not name:
                name = str(known.get("full_name") or "")
            if not username and known.get("username"):
                username = f"@{known['username']}"
    name = name or "—"
    username = username or "—"
    card = (
        f"{header}\n"
        f"🎫 تیکت #T{ticket['id']}\n"
        f"از: {name} ({username} · id={uid})\n\n"
        f"{_clip(body, 400)}"
    )
    markup = ticket_keyboard(ticket)
    staff_ids = sorted(
        set(deps.settings.bot.admin_ids)
        | set(getattr(deps.settings.bot, "support_ids", []) or [])
    )
    sent = 0
    for staff_id in staff_ids:
        try:
            await bot.send_message(staff_id, card, reply_markup=markup)
            sent += 1
        except Exception as exc:
            logger.warning("support notify to staff %s failed: %s", staff_id, exc)
    return sent


async def submit_user_support(deps: Deps, bot, user, text: str) -> str:
    """ثبت پیام کاربر در تیکت فعال یا ساخت تیکت تازه + اطلاع به کارکنان."""
    support = getattr(deps, "support", None)
    if support is None:
        from agenttg.telegram.account_handlers import forward_support

        return await forward_support(deps, bot, user, text)
    message = (text or "").strip()
    if not message:
        return (
            "📩 برای ارسال پیام به پشتیبانی بنویس: /support <متن پیام>\n"
            "یا از دکمهٔ «پشتیبانی» در منو استفاده کن."
        )
    limited = _rate_limited(deps, int(user.id))
    if limited:
        return limited
    if len(message) > _MAX_MESSAGE_CHARS:
        message = message[:_MAX_MESSAGE_CHARS]
    active = await support.get_active_ticket(int(user.id))
    if active is not None:
        await support.append_user_message(int(active["id"]), message, reopen=True)
        ticket = await support.get_ticket(int(active["id"])) or active
    else:
        ticket = await support.create_ticket(int(user.id), message)
    await notify_staff_new_ticket(deps, bot, ticket, message, user=user)
    return (
        f"✅ پیامت در تیکت #T{ticket['id']} ثبت شد؛ "
        "پاسخ پشتیبانی همین‌جا برایت فرستاده می‌شود."
    )


async def handle_ticket_input(deps: Deps, bot, user, text: str) -> str:
    """مصرف حالت awaiting_support_message."""
    state = deps.user_state.setdefault(int(user.id), {})
    state.pop("awaiting_support_message", None)
    body = (text or "").strip()
    if body.lower() in _CANCEL_TOKENS:
        return "❎ ارسال پیام پشتیبانی لغو شد."
    return await submit_user_support(deps, bot, user, body)


async def handle_support_reply_to_message(deps: Deps, bot, user, message) -> str | None:
    """پاسخ کاربر روی پیام رباتِ پشتیبانی در چت خصوصی → همان تیکت."""
    support = getattr(deps, "support", None)
    if support is None:
        return None
    replied = getattr(message, "reply_to_message", None)
    if replied is None:
        return None
    replied_id = getattr(replied, "message_id", None)
    if replied_id is None:
        return None
    ticket = await support.find_ticket_for_bot_message(int(user.id), int(replied_id))
    if ticket is None:
        return None
    body = (getattr(message, "text", None) or "").strip()
    if not body:
        return None
    limited = _rate_limited(deps, int(user.id))
    if limited:
        return limited
    if len(body) > _MAX_MESSAGE_CHARS:
        body = body[:_MAX_MESSAGE_CHARS]
    ok = await support.append_user_message(int(ticket["id"]), body, reopen=True)
    if not ok:
        return None
    updated = await support.get_ticket(int(ticket["id"])) or ticket
    await notify_staff_new_ticket(
        deps,
        bot,
        updated,
        body,
        user=user,
        header="📩 پاسخ جدید کاربر در تیکت",
    )
    return (
        f"✅ پیامت به تیکت #T{ticket['id']} اضافه شد؛ "
        "پاسخ پشتیبانی همین‌جا برایت فرستاده می‌شود."
    )


def _user_label(ticket: dict, known: dict | None) -> str:
    uid = int(ticket["user_id"])
    if known:
        name = str(known.get("full_name") or "").strip()
        username = str(known.get("username") or "").strip()
        details = " · ".join(part for part in (name, f"@{username}" if username else "") if part)
        return f"{uid}" + (f" ({details})" if details else "")
    return str(uid)


async def ticket_view(deps: Deps, ticket_id: int) -> tuple[str, InlineKeyboardMarkup]:
    support = getattr(deps, "support", None)
    if support is None:
        return "⚠️ سامانهٔ تیکت پشتیبانی در این نصب فعال نیست.", _panel_back_markup()
    ticket = await support.get_ticket(int(ticket_id))
    if ticket is None:
        return "⚠️ تیکت پیدا نشد.", _staff_back_markup()
    known = None
    store = getattr(deps, "settings_store", None)
    if store is not None and hasattr(store, "get_known_user"):
        try:
            known = await store.get_known_user(int(ticket["user_id"]))
        except Exception:
            known = None
    status = ticket.get("status") or "open"
    lines = [
        f"🎫 تیکت #T{ticket['id']}",
        f"وضعیت: {STATUS_LABELS.get(status, status)}",
        f"کاربر: {_user_label(ticket, known)}",
        f"آخرین به‌روزرسانی: {time.strftime('%Y-%m-%d %H:%M', time.localtime(float(ticket.get('updated_at') or 0)))}",
        "",
        "💬 پیام‌های اخیر:",
    ]
    messages = await support.list_messages(int(ticket["id"]), limit=5)
    if not messages:
        lines.append("هنوز پیامی ثبت نشده است.")
    for row in messages:
        sender = "👤 کاربر" if row.get("sender") == "user" else "🎧 پشتیبانی"
        lines.append(f"{sender}: {_clip(row.get('body') or '', 400)}")
    text = _clip("\n".join(lines), _MAX_VIEW_CHARS)
    return text, ticket_keyboard(ticket, include_panel=True)


async def tickets_text(
    deps: Deps, status: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    support = getattr(deps, "support", None)
    if support is None:
        return "⚠️ سامانهٔ تیکت پشتیبانی در این نصب فعال نیست.", _panel_back_markup()
    counts = await support.counts()
    rows = await support.list_tickets(status=status, limit=10)
    lines = [
        "🎫 تیکت‌های پشتیبانی",
        f"باز: {_fa(counts.get('open', 0))} · "
        f"پاسخ داده‌شده: {_fa(counts.get('pending', 0))} · "
        f"بسته: {_fa(counts.get('closed', 0))}",
        "",
    ]
    buttons: list[list[InlineKeyboardButton]] = []
    if not rows:
        lines.append("تیکتی برای نمایش نیست.")
    for row in rows:
        status_key = row.get("status") or "open"
        when = time.strftime("%m-%d %H:%M", time.localtime(float(row.get("updated_at") or 0)))
        lines.append(
            f"• #T{row['id']} · کاربر {row['user_id']} · "
            f"{STATUS_LABELS.get(status_key, status_key)} · {when}"
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    f"🎫 مشاهده #T{row['id']}",
                    callback_data=f"admin:ticket:view:{row['id']}",
                )
            ]
        )
    buttons.append(
        [
            InlineKeyboardButton("🔄 به‌روزرسانی", callback_data="admin:tickets"),
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
        ]
    )
    buttons.append(back_row())
    return _clip("\n".join(lines), _MAX_VIEW_CHARS), InlineKeyboardMarkup(buttons)


async def handle_support_callback(
    deps: Deps, bot, staff_id: int, action: str, arg: str = ""
) -> tuple[str, InlineKeyboardMarkup]:
    """مسیریاب callbackهای admin:ticket:* با بررسی نقش کارکنان."""
    if getattr(deps, "support", None) is None:
        return "⚠️ سامانهٔ تیکت پشتیبانی در این نصب فعال نیست.", _panel_back_markup()
    if not is_staff(deps.settings, int(staff_id)):
        return (
            "⛔ فقط ادمین یا پشتیبان ربات می‌توانند تیکت‌ها را مدیریت کنند.",
            _panel_back_markup(),
        )
    act = (action or "").strip().lower()
    try:
        ticket_id = int(str(arg).strip())
    except (TypeError, ValueError):
        return "⚠️ شناسهٔ تیکت نامعتبر است.", _staff_back_markup()
    ticket = await deps.support.get_ticket(ticket_id)
    if ticket is None:
        return "⚠️ تیکت پیدا نشد.", _staff_back_markup()
    if act == "view":
        return await ticket_view(deps, ticket_id)
    if act == "reply":
        state = deps.user_state.setdefault(int(staff_id), {})
        state["awaiting_ticket_reply"] = ticket_id
        text = (
            f"✍️ پاسخ به تیکت #T{ticket_id}\n\n"
            "متن پاسخ را بفرست؛ همین پیام برای کاربر ارسال و در تیکت ذخیره می‌شود.\n"
            "/cancel برای انصراف."
        )
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🎫 مشاهده تیکت", callback_data=f"admin:ticket:view:{ticket_id}"
                    ),
                    InlineKeyboardButton("❌ لغو", callback_data="admin:tickets"),
                ],
                [
                    InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
                ],
                back_row(),
            ]
        )
        return text, markup
    if act == "close":
        await deps.support.set_status(ticket_id, "closed")
        await _audit(deps, staff_id, "ticket_close", ticket_id)
        view_text, view_markup = await ticket_view(deps, ticket_id)
        return f"✅ تیکت #T{ticket_id} بسته شد.\n\n{view_text}", view_markup
    if act == "reopen":
        await deps.support.set_status(ticket_id, "open")
        await _audit(deps, staff_id, "ticket_reopen", ticket_id)
        view_text, view_markup = await ticket_view(deps, ticket_id)
        return f"✅ تیکت #T{ticket_id} باز شد.\n\n{view_text}", view_markup
    return await tickets_text(deps)


async def handle_ticket_reply_input(
    deps: Deps, bot, staff_id: int, chat_id: int, text: str
) -> tuple[str, InlineKeyboardMarkup]:
    """مصرف awaiting_ticket_reply: ارسال پاسخ به کاربر و ذخیرهٔ شناسهٔ پیام."""
    _ = chat_id
    if getattr(deps, "support", None) is None:
        return "⚠️ سامانهٔ تیکت پشتیبانی در این نصب فعال نیست.", _panel_back_markup()
    if not is_staff(deps.settings, int(staff_id)):
        return (
            "⛔ فقط ادمین یا پشتیبان ربات می‌توانند تیکت‌ها را مدیریت کنند.",
            _panel_back_markup(),
        )
    state = deps.user_state.setdefault(int(staff_id), {})
    raw_id = state.get("awaiting_ticket_reply")
    try:
        ticket_id = int(raw_id)
    except (TypeError, ValueError):
        return "⚠️ درخواست پاسخ فعالی وجود ندارد.", _staff_back_markup()
    body = (text or "").strip()
    if body.lower() in _CANCEL_TOKENS:
        state.pop("awaiting_ticket_reply", None)
        return "❎ پاسخ به تیکت لغو شد.", _staff_back_markup()
    if not body:
        return "⚠️ متن پاسخ خالی است؛ دوباره بفرست یا /cancel بزن.", _staff_back_markup()
    ticket = await deps.support.get_ticket(ticket_id)
    if ticket is None:
        state.pop("awaiting_ticket_reply", None)
        return "⚠️ تیکت پیدا نشد.", _staff_back_markup()
    if len(body) > 3500:
        body = body[:3500]
    deliver_text = f"📩 پاسخ پشتیبانی — تیکت #T{ticket_id}\n\n{body}"
    # اول در دیتابیس ثبت کن؛ اگر ارسال تلگرام شکست خورد همان رکورد را rollback می‌کنیم
    # تا کاربر پیام دریافت‌شده‌ای بدون ثبت در تیکت نداشته باشد.
    try:
        stored_id = await deps.support.add_staff_message(ticket_id, int(staff_id), body)
    except Exception as exc:
        logger.warning("support reply store failed for ticket %s: %s", ticket_id, exc)
        view_text, view_markup = await ticket_view(deps, ticket_id)
        return (
            "⚠️ ذخیرهٔ پاسخ ناموفق بود؛ پیامی ارسال نشد و وضعیت تیکت تغییر نکرد.\n\n"
            + view_text,
            view_markup,
        )
    if stored_id is None:
        state.pop("awaiting_ticket_reply", None)
        return "⚠️ تیکت پیدا نشد.", _staff_back_markup()
    try:
        sent = await bot.send_message(int(ticket["user_id"]), deliver_text)
    except Exception as exc:
        logger.warning("support reply to user %s failed: %s", ticket["user_id"], exc)
        try:
            await deps.support.delete_message(
                stored_id,
                restore_status=ticket.get("status"),
                restore_updated_at=ticket.get("updated_at"),
                restore_closed_at=ticket.get("closed_at"),
            )
        except Exception:
            logger.exception("support reply rollback failed for ticket %s", ticket_id)
        view_text, view_markup = await ticket_view(deps, ticket_id)
        return (
            "⚠️ ارسال پاسخ به کاربر ناموفق بود؛ پیام ذخیره نشد و وضعیت تیکت تغییر نکرد.\n\n"
            + view_text,
            view_markup,
        )
    message_id = getattr(sent, "message_id", None)
    if message_id is not None:
        try:
            await deps.support.set_telegram_message_id(stored_id, int(message_id))
        except Exception as exc:
            logger.warning("support reply telegram id update failed for ticket %s: %s", ticket_id, exc)
    state.pop("awaiting_ticket_reply", None)
    await _audit(deps, staff_id, "ticket_reply", ticket_id, params=f"message_id={message_id}")
    view_text, view_markup = await ticket_view(deps, ticket_id)
    return f"✅ پاسخ برای کاربر تیکت #T{ticket_id} ارسال شد.\n\n{view_text}", view_markup
