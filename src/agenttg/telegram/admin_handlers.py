"""پنل مدیریت و پشتیبانی داخل خود ربات (کنترل کامل بدون نیاز به مینی‌اپ وب).

روی نصب‌هایی که وب‌اپ ندارند (مثل Altare) تنها سطح کنترل تیم همین‌جاست.
ادمین به همهٔ ابزارها دسترسی دارد؛ پشتیبان فقط داشبورد، تیکت‌ها، کاربران
(فقط مشاهده)، سفارش‌ها (فقط مشاهده) و بازخورد را می‌بیند و بررسی نقش
سمت سرور انجام می‌شود.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import RetryAfter

from agenttg.admin_service import (
    SEGMENTS,
    dashboard_data,
    funnel_data,
    search_users,
    segment_user_ids,
    user_profile,
)
from agenttg.agent import Deps
from agenttg.backup import run_backup
from agenttg.payments import format_toman, format_usdt, order_meta
from agenttg.telegram.account_handlers import erase_user_data
from agenttg.telegram.auth import is_admin, is_staff, is_support
from agenttg.telegram.keyboards import back_row
from agenttg.telegram.support_handlers import (
    handle_support_callback,
    handle_ticket_reply_input,
    tickets_text,
)
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[3]

DENIED_OWNER_TEXT = "⛔ این عملیات فقط برای مالک ربات است."
DENIED_STAFF_TEXT = "⛔ فقط ادمین یا پشتیبان ربات می‌توانند از پنل مدیریت استفاده کنند."

_FLAGS = (
    "awaiting_admin_grant",
    "awaiting_admin_grant_target",
    "awaiting_admin_broadcast",
    "awaiting_admin_block",
    "awaiting_admin_block_target",
    "awaiting_admin_wipe",
    "awaiting_admin_search",
    "awaiting_admin_model",
    "awaiting_ticket_reply",
    "awaiting_support_message",
    "admin_broadcast_draft",
    "admin_broadcast_segment",
    "admin_promo_draft",
    "awaiting_promo_code",
)
_CANCEL_TOKENS = frozenset({"لغو", "انصراف", "cancel", "/cancel"})
_ASCII_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
# فاصلهٔ کوتاه بین ارسال‌های موفق برای ماندن زیر سقف سراسری تلگرام در پیام همگانی.
BROADCAST_SEND_DELAY_SECONDS = 0.05

_STATUS_LABELS = {
    "pending": "⏳ در انتظار پرداخت",
    "awaiting_review": "📝 در انتظار بررسی",
    "paid": "✅ پرداخت‌شده",
    "expired": "⌛ منقضی",
    "canceled": "❌ لغوشده",
    "failed": "⚠️ ناموفق",
}
_METHOD_LABELS = {
    "card": "💳 کارت‌به‌کارت",
    "online": "🌐 درگاه آنلاین",
    "crypto": "₿ USDT-TRC20",
}
_FILTER_STATUS = {
    "all": None,
    "review": "awaiting_review",
    "pending": "pending",
    "paid": "paid",
}
_FILTER_LABELS = {
    "all": "همه",
    "review": "در انتظار بررسی",
    "pending": "در انتظار پرداخت",
    "paid": "پرداخت‌شده",
}
SEGMENT_LABELS = {
    "all": "👥 همه (all)",
    "active": "🟢 فعال ۷ روز (active)",
    "inactive": "⚪ غیرفعال (inactive)",
    "new": "✨ تازه‌واردها (new)",
    "payers": "💳 خریداران (payers)",
    "non_payers": "🆓 بدون خرید (non_payers)",
}
_ROLE_LABELS = {"admin": "مالک/ادمین", "support": "پشتیبان", "user": "کاربر عادی"}


def clear_admin_pending(deps: Deps, admin_id: int) -> None:
    """هر درخواست نیمه‌کارهٔ پنل مدیریت/پشتیبانی/کد را لغو می‌کند."""
    state = deps.user_state.get(admin_id)
    if not state:
        return
    for flag in _FLAGS:
        state.pop(flag, None)


def _fa(n) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _to_ascii(text: str) -> str:
    return (text or "").translate(_ASCII_DIGITS)


def _parse_int(text: str) -> int | None:
    value = _to_ascii(text).strip().replace("٬", "").replace("،", "").replace(",", "")
    value = value.replace(" ", "")
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _clip(text: str, limit: int) -> str:
    value = str(text or "")
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)] + "…"


def _role_of(settings, uid: int) -> str:
    if is_admin(settings, uid):
        return "admin"
    if is_support(settings, uid):
        return "support"
    return "user"


def _denied_owner() -> tuple[str, InlineKeyboardMarkup]:
    return DENIED_OWNER_TEXT, admin_sub_keyboard()


def admin_keyboard(role: str = "admin") -> InlineKeyboardMarkup:
    if role == "support":
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📊 داشبورد", callback_data="admin:panel"),
                    InlineKeyboardButton("🎫 تیکت‌ها", callback_data="admin:tickets"),
                ],
                [
                    InlineKeyboardButton("👥 کاربران", callback_data="admin:users"),
                    InlineKeyboardButton("💳 سفارش‌ها", callback_data="admin:orders"),
                ],
                [
                    InlineKeyboardButton("📊 بازخورد کاربران", callback_data="admin:feedback"),
                ],
                back_row(),
            ]
        )
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📊 داشبورد", callback_data="admin:panel"),
                InlineKeyboardButton("🎫 تیکت‌ها", callback_data="admin:tickets"),
            ],
            [
                InlineKeyboardButton("👥 کاربران و اعتبار", callback_data="admin:users"),
                InlineKeyboardButton("💳 سفارش‌ها و درآمد", callback_data="admin:orders"),
            ],
            [
                InlineKeyboardButton("🛒 قیف فروش", callback_data="admin:funnel"),
                InlineKeyboardButton("📣 پیام همگانی", callback_data="admin:broadcast"),
            ],
            [
                InlineKeyboardButton("🎁 کدهای هدیه/تخفیف", callback_data="admin:promos"),
                InlineKeyboardButton("🛠 کنترل سیستم", callback_data="admin:sys"),
            ],
            [
                InlineKeyboardButton("📊 تحلیل و رشد", callback_data="admin:analytics"),
                InlineKeyboardButton("📈 مصرف ۷ روزه", callback_data="admin:usage"),
            ],
            [
                InlineKeyboardButton("📜 آخرین اکشن‌ها", callback_data="admin:audit"),
                InlineKeyboardButton("📊 بازخورد کاربران", callback_data="admin:feedback"),
            ],
            [
                InlineKeyboardButton("🚫 کاربران مسدود", callback_data="admin:blocked"),
                InlineKeyboardButton("🗑 پاک‌سازی دادهٔ کاربر", callback_data="admin:wipe"),
            ],
            [
                InlineKeyboardButton("📊 وضعیت سرویس", callback_data="admin:status"),
                InlineKeyboardButton("⭐ افزودن اعتبار", callback_data="admin:grant"),
            ],
            back_row(),
        ]
    )


def admin_sub_keyboard() -> InlineKeyboardMarkup:
    """زیرمنوی برگشت به پنل مدیریت و خانه، برای صفحات داخلی پنل."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


def _sys_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🛠 کنترل سیستم", callback_data="admin:sys")],
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


async def _audit(deps: Deps, admin_id: int, action: str, target, params: str = "") -> None:
    try:
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        await audit.record(admin_id, action, str(target), "done", params=params)
    except Exception as exc:
        logger.debug("admin audit record failed: %s", exc)


async def _known_stats(deps: Deps) -> dict:
    store = deps.settings_store
    if store is None or not hasattr(store, "known_user_stats"):
        return {"total": 0, "active_24h": 0, "active_7d": 0, "new_7d": 0}
    try:
        return await store.known_user_stats()
    except Exception as exc:
        logger.debug("known stats failed: %s", exc)
        return {"total": 0, "active_24h": 0, "active_7d": 0, "new_7d": 0}


def _cost_label(cost: float, currency: str) -> str:
    code = (currency or "").upper()
    if code in ("IRT", "TOMAN"):
        return f"{_fa(round(cost))} تومان"
    if code == "IRR":
        return f"{_fa(round(cost))} ریال"
    if code == "USD":
        return f"${cost:.2f}"
    return f"{_fa(round(cost))} {currency}".rstrip()


async def analytics_text(deps: Deps) -> str:
    """تحلیل رشد و سلامت محصول از دادهٔ واقعی کاربران (برای پنل مالک)."""
    stats = await _known_stats(deps)
    lines = [
        "📊 تحلیل و رشد",
        "",
        f"👥 کاربران شناخته‌شده: {_fa(stats['total'])}",
        f"🟢 فعال ۲۴ ساعت: {_fa(stats['active_24h'])} · فعال ۷ روز: {_fa(stats['active_7d'])}",
        f"✨ تازه در ۷ روز: {_fa(stats['new_7d'])}",
    ]
    if deps.credits is not None:
        total_credits = (
            await deps.credits.total_credits() if hasattr(deps.credits, "total_credits") else 0
        )
        lines.append(f"⭐ اعتبار در گردش: {_fa(total_credits)}")
    if deps.settings_store is not None:
        blocked = await deps.settings_store.list_blocked(100000)
        lines.append(f"🚫 مسدود: {_fa(len(blocked))}")
    store = getattr(deps, "feedback", None)
    if store is not None:
        fb = await store.stats(recent_limit=0)
        total = fb["up"] + fb["down"]
        if total:
            pct = round(100 * fb["up"] / total)
            lines.append(
                f"💬 رضایت پاسخ‌ها: {_fa(pct)}٪ (👍 {_fa(fb['up'])} · 👎 {_fa(fb['down'])})"
            )
        else:
            lines.append("💬 هنوز بازخوردی ثبت نشده است.")
    if deps.usage_store is not None:
        summary = await deps.usage_store.summary(7)
        currency = getattr(deps.settings.models, "pricing_currency", "") or ""
        cost = _cost_label(summary["total_cost"], currency)
        lines.append(
            f"🤖 مصرف ۷ روز: {_fa(summary['total_tokens'])} توکن · هزینهٔ تخمینی {cost}"
        )
    lines.append("\nآمار از تعامل واقعی کاربران با ربات ساخته می‌شود.")
    return "\n".join(lines)


async def panel_text(deps: Deps) -> str:
    data = await dashboard_data(deps)
    webapp = "فعال" if data["webapp_enabled"] else "غیرفعال — کنترل کامل از همین پنل"
    lines = [
        "🛡 پنل مدیریت",
        "",
        f"💰 درآمد امروز: {format_toman(data['revenue_today'])} تومان",
        (
            f"📅 درآمد ۷ روز: {format_toman(data['revenue_7d'])} تومان · "
            f"۳۰ روز: {format_toman(data['revenue_30d'])} تومان"
        ),
        (
            f"🧾 سفارش‌ها: پرداخت‌شده امروز {_fa(data['paid_orders_today'])} · "
            f"در انتظار بررسی {_fa(data['awaiting_review_orders'])} · "
            f"در انتظار پرداخت {_fa(data['pending_orders'])}"
        ),
        (
            f"🎫 تیکت‌ها: باز {_fa(data['tickets_open'])} · "
            f"پاسخ‌داده‌شده {_fa(data['tickets_pending'])}"
        ),
        (
            f"👥 کاربران شناخته‌شده: {_fa(data['users_total'])} "
            f"(فعال ۲۴س: {_fa(data['active_24h'])} · فعال ۷ روز: {_fa(data['active_7d'])})"
        ),
        (
            f"💳 خریداران: {_fa(data['payers'])} · "
            f"نرخ تبدیل: {_fa(data['conversion_rate'])}٪"
        ),
        f"⭐ اعتبار در گردش: {_fa(data['total_credits'])}",
        f"🎁 کدهای فعال: {_fa(data['active_codes'])} · 🚫 مسدود: {_fa(data['blocked'])}",
        f"مدل اصلی: {data['main_model']}",
        f"مدل کمکی: {data['utility_model']}",
        f"حالت صوتی پیش‌فرض: {data['voice_mode']}",
        f"پنل وب: {webapp}",
        "",
        "یک بخش را انتخاب کن:",
    ]
    return "\n".join(lines)


async def users_text(deps: Deps) -> str:
    rows = await deps.credits.list_balances(15) if deps.credits is not None else []
    stats = await _known_stats(deps)
    if not rows:
        return "👥 هنوز حسابی ثبت نشده است؛ حساب هر کاربر با اولین /start ساخته می‌شود."
    lines = [
        f"👥 کاربران و اعتبار (کل شناخته‌شده: {_fa(stats['total'])})",
        "",
    ]
    lines.extend(f"• {_fa(r['user_id'])} · ⭐ {_fa(r['credits'])}" for r in rows)
    return "\n".join(lines)


async def _users_page(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    stats = await _known_stats(deps)
    store = deps.settings_store
    records: list[dict] = []
    if store is not None and hasattr(store, "list_known_user_records"):
        try:
            records = await store.list_known_user_records(limit=10)
        except Exception:
            records = []
    lines = [
        "👥 کاربران",
        "",
        f"کاربران شناخته‌شده: {_fa(stats['total'])} · فعال ۲۴ ساعت: {_fa(stats['active_24h'])}",
        "",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    if not records:
        lines.append("هنوز کاربری ثبت نشده است؛ با اولین /start کاربران اینجا ظاهر می‌شوند.")
    for rec in records:
        uid = int(rec["user_id"])
        name = str(rec.get("full_name") or "").strip()
        username = str(rec.get("username") or "").strip()
        label_bits = " · ".join(part for part in (name or "—", f"@{username}" if username else "", str(uid)) if part)
        lines.append(f"• {label_bits}")
        button_text = _clip(f"👤 {name or (('@' + username) if username else str(uid))} · {uid}", 40)
        rows.append([InlineKeyboardButton(button_text, callback_data=f"admin:u:{uid}")])
    rows.append([InlineKeyboardButton("🔍 جست‌وجوی کاربر", callback_data="admin:user_search")])
    rows.append(
        [
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
        ]
    )
    rows.append(back_row())
    return _clip("\n".join(lines), 3800), InlineKeyboardMarkup(rows)


async def usage_text(deps: Deps) -> str:
    if deps.usage_store is None:
        return "📈 آمار مصرف در این نصب فعال نیست."
    summary = await deps.usage_store.summary(7)
    currency = getattr(deps.settings.models, "pricing_currency", "") or ""
    lines = [
        "📈 مصرف ۷ روز اخیر:",
        "",
        f"• توکن کل: {_fa(summary['total_tokens'])}",
        f"• هزینهٔ تخمینی: {_cost_label(summary['total_cost'], currency)}",
    ]
    for row in summary["by_model"][:6]:
        lines.append(f"• {row['model']}: {_fa(row['tokens'])} توکن")
    return "\n".join(lines)


async def audit_text(deps: Deps) -> str:
    audit = AuditLog(actions_db_path(deps.settings))
    await audit.setup()
    rows = await audit.recent(10)
    if not rows:
        return "📜 هنوز اکشنی در سامانهٔ اکشن‌ها ثبت نشده است."
    lines = [
        f"• {r['action']} ← {r['target']} | {r['result']} | "
        f"{time.strftime('%H:%M', time.localtime(r['ts']))}"
        for r in rows
    ]
    return "📜 آخرین اکشن‌ها:\n\n" + "\n".join(lines)


async def blocked_text(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    rows = await deps.settings_store.list_blocked(20) if deps.settings_store is not None else []
    lines = ["🚫 کاربران مسدود", ""]
    buttons: list[list[InlineKeyboardButton]] = []
    if not rows:
        lines.append("هیچ کاربری مسدود نیست.")
    for row in rows:
        suffix = f" — {row['reason']}" if row["reason"] else ""
        lines.append(f"• {_fa(row['user_id'])}{suffix}")
        buttons.append(
            [
                InlineKeyboardButton(
                    f"✅ رفع مسدودیت {_fa(row['user_id'])}",
                    callback_data=f"admin:u:unblock:{row['user_id']}",
                )
            ]
        )
    buttons.append([InlineKeyboardButton("🚫 مسدود کردن کاربر جدید", callback_data="admin:block")])
    buttons.append([InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")])
    buttons.append(back_row())
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def wipe_user_data(deps: Deps, target_id: int, aliases=None) -> dict:
    """پاک‌سازی داده‌های یک کاربر در همهٔ انبارها؛ شمارش هر بخش را برمی‌گرداند."""
    return await erase_user_data(deps, target_id, aliases=aliases, ledger_reason="admin:wipe")


def _wipe_summary(target: int, counts: dict) -> str:
    return (
        f"🗑 داده‌های کاربر {_fa(target)} پاک شد:\n"
        f"• حافظه: {_fa(counts['memories'])} · سند: {_fa(counts['documents'])} · "
        f"یادآور: {_fa(counts['reminders'])}\n"
        f"• صدا: {_fa(counts['voice_assets'])} · تصویر: {_fa(counts.get('image_assets', 0))} · "
        f"علیاس: {_fa(counts['aliases'])} · بازخورد: {_fa(counts.get('feedback', 0))}\n"
        f"• تیکت: {_fa(counts.get('support_tickets', 0))} · "
        f"گفتگو: {_fa(counts.get('threads', 0))} · ژورنال گروه: "
        f"{_fa(counts.get('journal_messages', 0))} · رکورد مصرف: {_fa(counts.get('usage_rows', 0))}\n"
        f"• تنظیمات حذف شد: {'بله' if counts['settings'] else 'خیر'} · "
        f"موجودی صفر شد: {'بله' if counts['credits_zeroed'] else 'خیر'}\n"
        "توجه: گردش اعتبار (ledger) و سوابق مالی/مصرف کدها برای حسابداری و جلوگیری از سوءاستفاده نگه داشته می‌شود."
    )


async def _grant(deps: Deps, admin_id: int, body: str) -> str:
    parts = body.split()
    if len(parts) < 2:
        return "فرمت درست: <آیدی عددی کاربر> <مقدار اعتبار> [دلیل]\nمثلاً: 123456789 10 هدیه"
    target = _parse_int(parts[0])
    amount = _parse_int(parts[1])
    if target is None or amount is None:
        return "آیدی و مقدار باید عددی باشند."
    if not 1 <= amount <= 10000:
        return "مقدار اعتبار باید بین ۱ تا ۱۰۰۰۰ باشد."
    if deps.credits is None:
        return "سامانهٔ اعتبار در این نصب فعال نیست."
    reason = " ".join(parts[2:])[:60] or "grant"
    balance = await deps.credits.add(target, amount, f"admin:{admin_id}:{reason}")
    await _audit(deps, admin_id, "admin_credit", target, params=f"+{amount} {reason}")
    return f"✅ {_fa(amount)} اعتبار به کاربر {_fa(target)} اضافه شد.\n⭐ موجودی جدید: {_fa(balance)}"


async def _grant_target(deps: Deps, admin_id: int, target: int, body: str) -> str:
    parts = body.split(maxsplit=1)
    if not parts:
        return "⚠️ مقدار اعتبار را بفرست؛ مثلاً: 5 هدیه"
    amount = _parse_int(parts[0])
    if amount is None or not 1 <= amount <= 10000:
        return "⚠️ مقدار اعتبار باید بین ۱ تا ۱۰۰۰۰ باشد."
    if deps.credits is None:
        return "سامانهٔ اعتبار در این نصب فعال نیست."
    reason = (parts[1].strip() if len(parts) > 1 else "")[:60] or "grant"
    balance = await deps.credits.add(target, amount, f"admin:{admin_id}:{reason}")
    await _audit(deps, admin_id, "admin_credit", target, params=f"+{amount} {reason}")
    return f"✅ {_fa(amount)} اعتبار به کاربر {_fa(target)} اضافه شد.\n⭐ موجودی جدید: {_fa(balance)}"


def _format_order_line(order: dict) -> str:
    status = order.get("status") or "pending"
    method = order.get("method") or ""
    amount = order.get("amount_toman")
    if method == "crypto":
        amount_text = f"{format_usdt(order.get('amount_usdt') or 0)} USDT"
    else:
        amount_text = f"{format_toman(amount or 0)} تومان"
    when = time.strftime("%m-%d %H:%M", time.localtime(float(order.get("created_at") or 0)))
    line = (
        f"• {_STATUS_LABELS.get(status, status)} | {_METHOD_LABELS.get(method, method)} | "
        f"{order.get('package')} | {amount_text} | کاربر {order.get('user_id')} | {when}\n"
        f"  سفارش: {order.get('order_id')}"
    )
    if order.get("track_code"):
        line += f" | کد پیگیری: {order.get('track_code')}"
    if order.get("ref_code"):
        line += f" | مرجع: {order.get('ref_code')}"
    meta = order_meta(order)
    promo = str(meta.get("promo_code") or "")
    if promo:
        line += f" | کد تخفیف: {promo}"
    return line


async def _orders_page(
    deps: Deps, viewer_id: int, filter_key: str = "all"
) -> tuple[str, InlineKeyboardMarkup]:
    is_admin_view = is_admin(deps.settings, viewer_id)
    filter_key = filter_key if filter_key in _FILTER_STATUS else "all"
    data = await dashboard_data(deps)
    payments = getattr(deps, "payments", None)
    lines = [
        "💳 سفارش‌ها و درآمد",
        "",
        f"💰 درآمد امروز: {format_toman(data['revenue_today'])} تومان",
        (
            f"📅 درآمد ۷ روز: {format_toman(data['revenue_7d'])} تومان · "
            f"۳۰ روز: {format_toman(data['revenue_30d'])} تومان"
        ),
        f"₿ USDT ۳۰ روز: {format_usdt(data['usdt_30d'])}",
        (
            f"🧾 در انتظار بررسی: {_fa(data['awaiting_review_orders'])} · "
            f"در انتظار پرداخت: {_fa(data['pending_orders'])}"
        ),
    ]
    if not is_admin_view:
        lines.append("👁 حالت مشاهده: فقط مالک ربات می‌تواند سفارش‌ها را تأیید یا رد کند.")
    lines.append("")
    lines.append(f"فیلتر فعلی: {_FILTER_LABELS[filter_key]}")
    lines.append("")
    orders: list[dict] = []
    if payments is None:
        lines.append("⚠️ سامانهٔ پرداخت در این نصب فعال نیست.")
    else:
        try:
            orders = await payments.search(
                "", status=_FILTER_STATUS[filter_key], limit=10
            )
        except Exception as exc:
            logger.debug("orders search failed: %s", exc)
            orders = []
        if not orders:
            lines.append("سفارشی در این فیلتر ثبت نشده است.")
        for order in orders:
            lines.append(_format_order_line(order))
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("🧾 همه", callback_data="admin:orders:all"),
            InlineKeyboardButton("📝 در انتظار بررسی", callback_data="admin:orders:review"),
        ],
        [
            InlineKeyboardButton("⏳ در انتظار پرداخت", callback_data="admin:orders:pending"),
            InlineKeyboardButton("✅ پرداخت‌شده", callback_data="admin:orders:paid"),
        ],
    ]
    if is_admin_view and payments is not None:
        review_orders = [o for o in orders if o.get("status") == "awaiting_review"]
        if filter_key in ("paid", "pending"):
            try:
                review_orders = await payments.search("", status="awaiting_review", limit=8)
            except Exception:
                review_orders = []
        for order in review_orders[:8]:
            oid = order.get("order_id")
            rows.append(
                [
                    InlineKeyboardButton(
                        f"✅ تأیید {str(oid)[:8]}", callback_data=f"pay:admin_ok:{oid}"
                    ),
                    InlineKeyboardButton("❌ رد", callback_data=f"pay:admin_no:{oid}"),
                ]
            )
    rows.append(
        [
            InlineKeyboardButton("🔄 به‌روزرسانی", callback_data="admin:orders"),
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
        ]
    )
    rows.append(back_row())
    return _clip("\n".join(lines), 3900), InlineKeyboardMarkup(rows)


def _segment_label(segment: str) -> str:
    return SEGMENT_LABELS.get(segment, segment)


async def _funnel_page(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    data = await funnel_data(deps)
    lines = ["📊 قیف فروش", ""]
    for stage in data["stages"]:
        lines.append(
            f"• {stage['label']}: {_fa(stage['count'])} ({_fa(stage['pct'])}٪)"
        )
    lines.extend(
        [
            "",
            f"💰 درآمد ۷ روز: {format_toman(data['revenue_7d'])} تومان",
            f"📅 درآمد ۳۰ روز: {format_toman(data['revenue_30d'])} تومان",
            f"₿ USDT ۳۰ روز: {format_usdt(data['usdt_30d'])}",
            "",
            "💳 تفکیک روش‌های ۳۰ روز:",
        ]
    )
    by_method = data.get("by_method_30d") or {}
    if not by_method:
        lines.append("• هنوز پرداخت موفقی در ۳۰ روز اخیر ثبت نشده است.")
    for method, info in by_method.items():
        label = _METHOD_LABELS.get(method, method)
        usdt = info.get("usdt") or 0
        extra = f" · {format_usdt(usdt)} USDT" if usdt else ""
        lines.append(
            f"• {label} ({method}): {_fa(info.get('count', 0))} سفارش · "
            f"{format_toman(info.get('toman', 0))} تومان{extra}"
        )
    by_package = data.get("by_package_30d") or {}
    if by_package:
        lines.append("")
        lines.append("📦 تفکیک بسته‌های ۳۰ روز:")
        for package, info in by_package.items():
            lines.append(
                f"• {package}: {_fa(info.get('count', 0))} سفارش · "
                f"{format_toman(info.get('toman', 0))} تومان"
            )
    stars = data.get("stars_30d") or {}
    lines.append("")
    lines.append(
        f"⭐ Stars ۳۰ روز: {_fa(stars.get('count', 0))} خرید · "
        f"{_fa(stars.get('credits', 0))} اعتبار"
    )
    return _clip("\n".join(lines), 3900), admin_sub_keyboard()


async def _broadcast_page(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        "📣 پیام همگانی",
        "",
        "سگمنت گیرندگان را انتخاب کن؛ متن پیام را می‌فرستی، پیش‌نمایش می‌بینی و "
        "فقط بعد از تأیید ارسال می‌شود.",
        "",
        "🕘 تاریخچه:",
    ]
    growth = getattr(deps, "growth", None)
    history: list[dict] = []
    if growth is not None and hasattr(growth, "list_broadcasts"):
        try:
            history = await growth.list_broadcasts(5)
        except Exception as exc:
            logger.debug("broadcast history load failed: %s", exc)
    if not history:
        lines.append("هنوز پیام همگانی فرستاده نشده است.")
    for row in history:
        seg = str(row.get("segment") or "all")
        preview = _clip(str(row.get("text") or "").replace("\n", " "), 60)
        when = time.strftime(
            "%m-%d %H:%M", time.localtime(float(row.get("created_at") or 0))
        )
        lines.append(
            f"• {_segment_label(seg)} · ✅ {_fa(row.get('sent', 0))} · "
            f"❌ {_fa(row.get('failed', 0))} · {when}\n  «{preview}»"
        )
    rows = [
        [
            InlineKeyboardButton(SEGMENT_LABELS["all"], callback_data="admin:bc_seg:all"),
            InlineKeyboardButton(SEGMENT_LABELS["active"], callback_data="admin:bc_seg:active"),
        ],
        [
            InlineKeyboardButton(SEGMENT_LABELS["inactive"], callback_data="admin:bc_seg:inactive"),
            InlineKeyboardButton(SEGMENT_LABELS["new"], callback_data="admin:bc_seg:new"),
        ],
        [
            InlineKeyboardButton(SEGMENT_LABELS["payers"], callback_data="admin:bc_seg:payers"),
            InlineKeyboardButton(
                SEGMENT_LABELS["non_payers"], callback_data="admin:bc_seg:non_payers"
            ),
        ],
        [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
        back_row(),
    ]
    return _clip("\n".join(lines), 3800), InlineKeyboardMarkup(rows)


async def _send_segmented(
    deps: Deps, bot, admin_id: int, segment: str, body: str
) -> tuple[list[int], int, int]:
    recipients = await segment_user_ids(deps, segment, exclude=admin_id)
    text = f"📣 پیام مدیریت:\n\n{body[:3500]}"
    sent = failed = 0
    for index, uid in enumerate(recipients):
        delivered = False
        for attempt in range(1, 5):
            try:
                await bot.send_message(uid, text)
                sent += 1
                delivered = True
                break
            except RetryAfter as exc:
                if attempt < 4:
                    delay = exc.retry_after
                    delay = (
                        delay.total_seconds()
                        if hasattr(delay, "total_seconds")
                        else float(delay)
                    )
                    await asyncio.sleep(min(max(float(delay), 0.5), 120.0))
                    continue
                failed += 1
            except Exception:
                failed += 1
                break
        if delivered and index < len(recipients) - 1:
            await asyncio.sleep(BROADCAST_SEND_DELAY_SECONDS)
    return recipients, sent, failed


async def _record_broadcast(
    deps: Deps, admin_id: int, segment: str, body: str, recipients: int, sent: int, failed: int
) -> None:
    growth = getattr(deps, "growth", None)
    if growth is not None and hasattr(growth, "record_broadcast"):
        try:
            await growth.record_broadcast(
                admin_id, segment, body, recipients, sent, failed
            )
        except Exception as exc:
            logger.debug("broadcast history record failed: %s", exc)
    await _audit(
        deps, admin_id, "admin_broadcast", segment, params=f"sent={sent} failed={failed}"
    )


async def _broadcast(
    deps: Deps, bot, admin_id: int, body: str, segment: str = "all"
) -> str:
    if not body:
        return "متن پیام همگانی خالی است؛ دوباره از پنل امتحان کن."
    segment = segment if segment in SEGMENTS else "all"
    recipients, sent, failed = await _send_segmented(deps, bot, admin_id, segment, body)
    await _record_broadcast(
        deps, admin_id, segment, body, len(recipients), sent, failed
    )
    return (
        f"📣 پیام همگانی فرستاده شد.\n"
        f"✅ موفق: {_fa(sent)} · ❌ ناموفق: {_fa(failed)}\n"
        f"🎯 سگمنت: {_segment_label(segment)}"
    )


async def _block(deps: Deps, admin_id: int, body: str) -> str:
    parts = body.split(maxsplit=1)
    target = _parse_int(parts[0]) if parts else None
    if target is None:
        return "آیدی عددی کاربر را بفرست؛ مثلاً: 123456789"
    if is_admin(deps.settings, target) or is_support(deps.settings, target):
        return "⛔ نمی‌توانی مالک، ادمین یا پشتیبان ربات را مسدود کنی."
    if deps.settings_store is None:
        return "سامانهٔ تنظیمات در این نصب فعال نیست."
    reason = parts[1] if len(parts) > 1 else ""
    await deps.settings_store.block(target, reason)
    await _audit(deps, admin_id, "admin_block", target, params=reason)
    return f"🚫 کاربر {_fa(target)} مسدود شد و دیگر نمی‌تواند از ربات استفاده کند."


async def _block_target(deps: Deps, admin_id: int, target: int, body: str) -> str:
    if is_admin(deps.settings, target) or is_support(deps.settings, target):
        return "⛔ نمی‌توانی مالک، ادمین یا پشتیبان ربات را مسدود کنی."
    if deps.settings_store is None:
        return "سامانهٔ تنظیمات در این نصب فعال نیست."
    reason = (body or "").strip()
    if reason in ("-", "—"):
        reason = ""
    await deps.settings_store.block(target, reason)
    await _audit(deps, admin_id, "admin_block", target, params=reason)
    return f"🚫 کاربر {_fa(target)} مسدود شد و دیگر نمی‌تواند از ربات استفاده کند."


async def _unblock_target(deps: Deps, admin_id: int, target: int) -> str:
    if deps.settings_store is None:
        return "سامانهٔ تنظیمات در این نصب فعال نیست."
    removed = await deps.settings_store.unblock(target)
    if removed:
        await _audit(deps, admin_id, "admin_unblock", target)
        return f"✅ رفع مسدودیت کاربر {_fa(target)} انجام شد."
    return f"ℹ️ کاربر {_fa(target)} مسدود نیست."


async def _wipe(deps: Deps, admin_id: int, body: str, aliases) -> str:
    try:
        target = _parse_int(body.split()[0])
    except (ValueError, IndexError):
        target = None
    if target is None:
        return "آیدی عددی کاربر را بفرست؛ مثلاً: 123456789"
    if is_admin(deps.settings, target) or is_support(deps.settings, target):
        return "⛔ دادهٔ مالک یا ادمین قابل پاک‌سازی از پنل نیست."
    counts = await wipe_user_data(deps, target, aliases=aliases)
    await _audit(deps, admin_id, "admin_wipe", target, params=str(counts))
    return _wipe_summary(target, counts)


async def _wipe_confirm(
    deps: Deps, admin_id: int, target: int
) -> tuple[str, InlineKeyboardMarkup]:
    if is_admin(deps.settings, target) or is_support(deps.settings, target):
        return (
            "⛔ دادهٔ مالک، ادمین یا پشتیبان قابل پاک‌سازی از پنل نیست.",
            admin_sub_keyboard(),
        )
    counts = await wipe_user_data(deps, target)
    await _audit(deps, admin_id, "admin_wipe", target, params=str(counts))
    return _wipe_summary(target, counts), admin_sub_keyboard()


async def feedback_text(deps: Deps) -> str:
    store = getattr(deps, "feedback", None)
    if store is None:
        return "📊 آمار بازخورد در این نصب فعال نیست."
    stats = await store.stats()
    lines = [
        "📊 بازخورد کاربران به پاسخ‌ها:",
        "",
        f"👍 مفید: {_fa(stats['up'])}",
        f"👎 نبود: {_fa(stats['down'])}",
    ]
    if stats["recent"]:
        lines.append("\nآخرین بازخوردها:")
        for row in stats["recent"]:
            emoji = "👍" if row["positive"] else "👎"
            lines.append(
                f"{emoji} {_fa(row['user_id'])} · {time.strftime('%H:%M', time.localtime(row['ts']))}"
            )
    return "\n".join(lines)


async def _profile_card(
    deps: Deps, target_id: int, *, viewer_is_admin: bool
) -> tuple[str, InlineKeyboardMarkup]:
    info = await user_profile(deps, target_id)
    known = info.get("known") or {}
    name = str(known.get("full_name") or "").strip() or "—"
    username_raw = str(known.get("username") or "").strip()
    username = f"@{username_raw}" if username_raw else "—"
    role = info.get("role") or "user"
    status_line = "🟢 فعال"
    if info.get("blocked"):
        reason = str(info.get("blocked_reason") or "").strip()
        status_line = "🚫 مسدود" + (f" — {reason}" if reason else "")
    lines = [
        f"👤 پروفایل کاربر {target_id}",
        f"نام: {name}",
        f"یوزرنیم: {username}",
        f"نقش: {_ROLE_LABELS.get(role, role)}",
        f"وضعیت: {status_line}",
        f"⭐ موجودی اعتبار: {_fa(info.get('balance', 0))}",
        (
            f"💳 خریدها: {_fa(info.get('paid_count', 0))} سفارش · "
            f"{format_toman(info.get('paid_total_toman', 0))} تومان"
        ),
        f"🎫 تیکت‌ها: {_fa(info.get('tickets_count', 0))}",
    ]
    if known:
        first_seen = time.strftime(
            "%Y-%m-%d", time.localtime(float(known.get("first_seen") or 0))
        )
        last_seen = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(float(known.get("last_seen") or 0))
        )
        lines.append(f"📅 اولین بازدید: {first_seen} · آخرین بازدید: {last_seen}")
    orders = info.get("orders") or []
    if orders:
        lines.append("")
        lines.append("🧾 آخرین سفارش‌ها:")
        for order in orders[:3]:
            lines.append("  " + _clip(_format_order_line(order).replace("\n", " "), 180))
    ledger = info.get("ledger") or []
    if ledger:
        lines.append("")
        lines.append("📒 آخرین گردش اعتبار:")
        for row in ledger[:3]:
            delta = int(row.get("delta") or 0)
            sign = "+" if delta >= 0 else ""
            lines.append(f"  • {sign}{_fa(delta)} · {row.get('reason')}")
    usage = info.get("usage_7d") or {}
    if usage.get("calls"):
        lines.append(
            f"🤖 مصرف ۷ روز: {_fa(usage.get('total', 0))} توکن · "
            f"{format_toman(usage.get('cost', 0))}"
        )
    text = _clip("\n".join(lines), 3900)
    rows: list[list[InlineKeyboardButton]] = []
    if viewer_is_admin:
        if info.get("blocked"):
            rows.append(
                [
                    InlineKeyboardButton(
                        "✅ رفع مسدودیت", callback_data=f"admin:u:unblock:{target_id}"
                    )
                ]
            )
        else:
            rows.append(
                [
                    InlineKeyboardButton(
                        "🚫 مسدود کردن", callback_data=f"admin:u:block:{target_id}"
                    )
                ]
            )
        rows.append(
            [
                InlineKeyboardButton(
                    "⭐ افزودن اعتبار", callback_data=f"admin:u:grant:{target_id}"
                ),
                InlineKeyboardButton(
                    "🗑 پاک‌سازی داده", callback_data=f"admin:u:wipe:{target_id}"
                ),
            ]
        )
    rows.append(
        [
            InlineKeyboardButton("👥 کاربران", callback_data="admin:users"),
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
        ]
    )
    rows.append(back_row())
    return text, InlineKeyboardMarkup(rows)


async def _search_results_page(
    deps: Deps, query: str, results: list[dict]
) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"🔍 نتایج جست‌وجو برای «{query}»", ""]
    rows: list[list[InlineKeyboardButton]] = []
    if not results:
        lines.append("نتیجه‌ای پیدا نشد. می‌توانی نام، یوزرنیم یا آیدی عددی دیگری را امتحان کنی.")
    for rec in results:
        uid = int(rec["user_id"])
        name = str(rec.get("full_name") or "").strip()
        username = str(rec.get("username") or "").strip()
        details = " · ".join(
            part for part in (name or "—", f"@{username}" if username else "", str(uid)) if part
        )
        lines.append(f"• {details}")
        label = _clip(f"👤 {name or (('@' + username) if username else str(uid))} · {uid}", 40)
        rows.append([InlineKeyboardButton(label, callback_data=f"admin:u:{uid}")])
    rows.append([InlineKeyboardButton("🔍 جست‌وجوی دوباره", callback_data="admin:user_search")])
    rows.append(
        [
            InlineKeyboardButton("👥 کاربران", callback_data="admin:users"),
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel"),
        ]
    )
    rows.append(back_row())
    return _clip("\n".join(lines), 3800), InlineKeyboardMarkup(rows)


def _runtime_root() -> Path:
    """ریشهٔ اجرای فعلی؛ سازگار با اجرا از هر cwd و تست‌های chdir موقت."""
    cwd = Path.cwd()
    if (cwd / "logs").exists():
        return cwd
    return PROJECT_ROOT


def _watchdog_fresh(max_age: float = 180.0) -> bool:
    hb = _runtime_root() / "logs" / "watchdog.heartbeat"
    try:
        return hb.exists() and (time.time() - hb.stat().st_mtime) <= max_age
    except OSError:
        return False


def _read_log_tail(max_lines: int = 15, clip: int = 200) -> str | None:
    path = _runtime_root() / "logs" / "agenttg.log"
    try:
        if not path.exists():
            return None
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    lines = [line.rstrip() for line in raw.splitlines() if line.strip()]
    tail = lines[-max_lines:]
    clipped = [line if len(line) <= clip else line[:clip] + "…" for line in tail]
    return "\n".join(clipped)


async def _sys_page(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    from agenttg.telegram import handlers as h

    status_text = await h.on_status(deps)
    payments = getattr(deps.settings, "payments", None)
    card = "✅" if getattr(payments, "card_ready", False) else "⛔"
    online = "✅" if getattr(payments, "online_ready", False) else "⛔"
    crypto = "✅" if getattr(payments, "crypto_ready", False) else "⛔"
    watchdog = "🟢 فعال" if _watchdog_fresh() else "⚪ غیرفعال/قدیمی"
    lines = [
        status_text,
        "",
        f"💳 پرداخت‌ها: کارت‌به‌کارت {card} · درگاه آنلاین {online} · USDT {crypto}",
        f"🐕 Watchdog: {watchdog}",
    ]
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📜 لاگ‌ها", callback_data="admin:sys:logs"),
                InlineKeyboardButton("🗄 بکاپ", callback_data="admin:sys:backup"),
            ],
            [
                InlineKeyboardButton("🔄 ری‌استارت", callback_data="admin:sys:restart"),
                InlineKeyboardButton("🤖 تغییر مدل", callback_data="admin:sys:model"),
            ],
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )
    return "\n".join(lines), markup


async def _sys_action(
    deps: Deps, bot, admin_id: int, action: str
) -> tuple[str, InlineKeyboardMarkup]:
    sub = action.split(":", 1)[1] if ":" in action else ""
    if sub == "logs":
        tail = _read_log_tail()
        if tail is None:
            return "📜 فایل لاگ پیدا نشد یا هنوز ساخته نشده است.", _sys_back_keyboard()
        return "📜 آخرین خطوط لاگ:\n\n" + tail, _sys_back_keyboard()
    if sub == "backup":
        root = _runtime_root()
        raw_data_dir = Path(deps.settings.db.sqlite_path).parent
        data_dir = raw_data_dir if raw_data_dir.is_absolute() else root / raw_data_dir
        try:
            out = await asyncio.to_thread(run_backup, root, data_dir)
        except Exception as exc:
            logger.warning("manual backup failed: %s", exc)
            out = None
        if out is None:
            return (
                "⚠️ بکاپ انجام نشد؛ فایلی برای بکاپ پیدا نشد.",
                _sys_back_keyboard(),
            )
        await _audit(deps, admin_id, "sys_backup", str(out))
        return (
            f"✅ بکاپ با موفقیت ساخته شد.\n📁 مسیر: {out}",
            _sys_back_keyboard(),
        )
    if sub == "restart":
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🤖 ربات", callback_data="admin:sys:restart_confirm:bot"
                    ),
                    InlineKeyboardButton(
                        "🎙 Cilla", callback_data="admin:sys:restart_confirm:cilla"
                    ),
                ],
                [
                    InlineKeyboardButton(
                        "♻️ هر دو", callback_data="admin:sys:restart_confirm:all"
                    )
                ],
                [InlineKeyboardButton("🛠 کنترل سیستم", callback_data="admin:sys")],
                [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
                back_row(),
            ]
        )
        return (
            "🔄 ری‌استارت سرویس‌ها\n\n"
            "کدام سرویس ری‌استارت شود؟\n"
            "⚠️ فقط وقتی watchdog فعال و به‌روز باشد اجرا می‌شود.",
            markup,
        )
    if sub.startswith("restart_confirm:"):
        target = sub.split(":", 1)[1].strip().lower()
        if target not in ("bot", "cilla", "all"):
            return (
                "⚠️ سرویس درخواستی نامعتبر است؛ یکی از bot، cilla یا all را انتخاب کن.",
                _sys_back_keyboard(),
            )
        if not _watchdog_fresh():
            return (
                "⚠️ watchdog فعال یا به‌روز نیست؛ برای ری‌استارت امن ابتدا "
                "scripts/watchdog.ps1 را اجرا کن.",
                _sys_back_keyboard(),
            )
        try:
            logs_dir = _runtime_root() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "control.request").write_text(target, encoding="utf-8")
        except OSError as exc:
            logger.warning("restart request write failed: %s", exc)
            return (
                "⚠️ ثبت درخواست ری‌استارت ممکن نشد؛ دوباره تلاش کن.",
                _sys_back_keyboard(),
            )
        await _audit(deps, admin_id, "sys_restart", target)
        return (
            f"✅ درخواست ری‌استارت «{target}» ثبت شد؛ watchdog در حداکثر ۶۰ ثانیه اعمال می‌کند.",
            _sys_back_keyboard(),
        )
    if sub == "model":
        state = deps.user_state.setdefault(admin_id, {})
        state["awaiting_admin_model"] = True
        return (
            "🤖 تغییر مدل سراسری ربات\n\n"
            "مدل جدید را با فرمت provider:model بفرست؛ مثلاً: 1xai:gpt-4o-mini\n"
            "/cancel برای انصراف.",
            _sys_back_keyboard(),
        )
    return await _sys_page(deps)


async def _handle_u_callback(
    deps: Deps, admin_id: int, parts: list[str]
) -> tuple[str, InlineKeyboardMarkup]:
    admin_view = is_admin(deps.settings, admin_id)
    if len(parts) < 2:
        return await _users_page(deps)
    sub = parts[1]
    if sub in ("grant", "block", "unblock", "wipe", "wipe_confirm"):
        if not admin_view:
            return _denied_owner()
        target = _parse_int(parts[2]) if len(parts) > 2 else None
        if target is None:
            return "⚠️ شناسهٔ کاربر نامعتبر است.", admin_sub_keyboard()
        if sub == "grant":
            state = deps.user_state.setdefault(admin_id, {})
            state["awaiting_admin_grant_target"] = target
            return (
                f"⭐ افزودن اعتبار دستی برای کاربر {target}\n\n"
                "مقدار اعتبار و دلیل را بفرست؛ مثلاً: 5 هدیه\n"
                "/cancel برای انصراف.",
                admin_sub_keyboard(),
            )
        if sub == "block":
            if is_admin(deps.settings, target) or is_support(deps.settings, target):
                return (
                    "⛔ نمی‌توانی مالک، ادمین یا پشتیبان ربات را مسدود کنی.",
                    admin_sub_keyboard(),
                )
            state = deps.user_state.setdefault(admin_id, {})
            state["awaiting_admin_block_target"] = target
            return (
                f"🚫 مسدود کردن کاربر {target}\n\n"
                "دلیل مسدودسازی را بفرست (یا «-» برای بدون دلیل):\n"
                "/cancel برای انصراف.",
                admin_sub_keyboard(),
            )
        if sub == "unblock":
            text = await _unblock_target(deps, admin_id, target)
            return text, admin_sub_keyboard()
        if sub == "wipe":
            if is_admin(deps.settings, target) or is_support(deps.settings, target):
                return (
                    "⛔ دادهٔ مالک، ادمین یا پشتیبان قابل پاک‌سازی از پنل نیست.",
                    admin_sub_keyboard(),
                )
            text = (
                f"🗑 پاک‌سازی دادهٔ کاربر {target}\n\n"
                "با تأیید، حافظه، اسناد، یادآورها، صداها، تصاویر، تیکت‌ها، "
                "گفتگوها، بازخورد، مصرف و تنظیمات حذف و موجودی صفر می‌شود.\n"
                "این عملیات قابل بازگشت نیست؛ برای تأیید دکمه را بزن."
            )
            markup = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✅ تأیید پاک‌سازی",
                            callback_data=f"admin:u:wipe_confirm:{target}",
                        ),
                        InlineKeyboardButton(
                            "❌ لغو", callback_data=f"admin:u:{target}"
                        ),
                    ],
                    [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
                    back_row(),
                ]
            )
            return text, markup
        return await _wipe_confirm(deps, admin_id, target)
    target = _parse_int(sub)
    if target is None:
        return "⚠️ شناسهٔ کاربر نامعتبر است.", admin_sub_keyboard()
    return await _profile_card(deps, target, viewer_is_admin=admin_view)


async def handle_admin_callback(
    deps: Deps, bot, uid: int, chat_id: int, action: str
) -> tuple[str, InlineKeyboardMarkup]:
    """مسیریاب همهٔ callbackهای admin:* با بررسی نقش سمت سرور."""
    _ = chat_id
    action = (action or "").strip()
    if action == "promos":
        from agenttg.telegram.promo_handlers import handle_promo_callback

        return await handle_promo_callback(deps, uid, "list", "")
    if action.startswith("promo:"):
        from agenttg.telegram.promo_handlers import handle_promo_callback

        rest = action.split(":", 1)[1]
        if ":" in rest:
            sub_action, sub_arg = rest.split(":", 1)
        else:
            sub_action, sub_arg = rest, ""
        return await handle_promo_callback(deps, uid, sub_action, sub_arg)

    settings = deps.settings
    if not is_staff(settings, uid):
        return _denied_owner()
    admin_view = is_admin(settings, uid)
    first = action.split(":", 1)[0]
    admin_only_prefixes = {
        "sys",
        "funnel",
        "broadcast",
        "bc_seg",
        "analytics",
        "audit",
        "grant",
        "wipe",
        "blocked",
        "usage",
        "status",
        "unblock",
    }
    if not admin_view and first in admin_only_prefixes:
        return _denied_owner()
    if action.startswith("u:"):
        parts = action.split(":")
        if len(parts) > 1 and parts[1] in (
            "grant",
            "block",
            "unblock",
            "wipe",
            "wipe_confirm",
        ) and not admin_view:
            return _denied_owner()

    role = _role_of(settings, uid)
    if action == "panel":
        clear_admin_pending(deps, uid)
        return await panel_text(deps), admin_keyboard(role)
    if action == "tickets":
        return await tickets_text(deps)
    if action.startswith("ticket:"):
        parts = action.split(":", 2)
        sub_action = parts[1] if len(parts) > 1 else ""
        sub_arg = parts[2] if len(parts) > 2 else ""
        return await handle_support_callback(deps, bot, uid, sub_action, sub_arg)
    if action == "users":
        return await _users_page(deps)
    if action == "user_search":
        state = deps.user_state.setdefault(uid, {})
        state["awaiting_admin_search"] = True
        markup = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("👥 کاربران", callback_data="admin:users")],
                [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
                back_row(),
            ]
        )
        return (
            "🔍 جست‌وجوی کاربر\n\n"
            "نام، یوزرنیم یا آیدی عددی کاربر را بفرست؛ /cancel برای انصراف.",
            markup,
        )
    if action.startswith("u:"):
        return await _handle_u_callback(deps, uid, action.split(":"))
    if action == "orders" or action.startswith("orders:"):
        filter_key = action.split(":", 1)[1] if ":" in action else "all"
        return await _orders_page(deps, uid, filter_key)
    if action == "funnel":
        return await _funnel_page(deps)
    if action == "broadcast":
        return await _broadcast_page(deps)
    if action.startswith("bc_seg:"):
        segment = action.split(":", 1)[1].strip().lower()
        if segment not in SEGMENTS:
            return "⚠️ سگمنت نامعتبر است.", admin_sub_keyboard()
        state = deps.user_state.setdefault(uid, {})
        state["awaiting_admin_broadcast"] = True
        state["admin_broadcast_segment"] = segment
        state.pop("admin_broadcast_draft", None)
        return (
            f"📣 پیام همگانی به سگمنت {_segment_label(segment)}\n\n"
            "متن پیام را بفرست؛ ابتدا پیش‌نمایش را می‌بینی و فقط بعد از تأیید ارسال می‌شود.\n"
            "/cancel برای انصراف.",
            admin_sub_keyboard(),
        )
    if action == "broadcast_confirm":
        state = deps.user_state.get(uid) or {}
        draft = state.get("admin_broadcast_draft")
        if not isinstance(draft, dict) or not str(draft.get("text") or "").strip():
            return (
                "⚠️ پیش‌نویس پیامی برای ارسال وجود ندارد.",
                admin_sub_keyboard(),
            )
        segment = str(draft.get("segment") or "all")
        if segment not in SEGMENTS:
            segment = "all"
        body = str(draft.get("text") or "").strip()
        state.pop("admin_broadcast_draft", None)
        state.pop("admin_broadcast_segment", None)
        state.pop("awaiting_admin_broadcast", None)
        recipients, sent, failed = await _send_segmented(
            deps, bot, uid, segment, body
        )
        await _record_broadcast(deps, uid, segment, body, len(recipients), sent, failed)
        return (
            f"📣 پیام همگانی فرستاده شد.\n"
            f"✅ موفق: {_fa(sent)} · ❌ ناموفق: {_fa(failed)}\n"
            f"👥 گیرندگان: {_fa(len(recipients))} · 🎯 سگمنت: {_segment_label(segment)}",
            admin_sub_keyboard(),
        )
    if action == "broadcast_cancel":
        state = deps.user_state.setdefault(uid, {})
        state.pop("admin_broadcast_draft", None)
        state.pop("admin_broadcast_segment", None)
        state.pop("awaiting_admin_broadcast", None)
        return "❎ ارسال پیام همگانی لغو شد.", admin_sub_keyboard()
    if action == "sys" or action.startswith("sys:"):
        if action == "sys":
            return await _sys_page(deps)
        return await _sys_action(deps, bot, uid, action)
    if action == "feedback":
        return await feedback_text(deps), admin_sub_keyboard()
    if action == "analytics":
        return await analytics_text(deps), admin_sub_keyboard()
    if action == "audit":
        return await audit_text(deps), admin_sub_keyboard()
    if action == "usage":
        return await usage_text(deps), admin_sub_keyboard()
    if action == "status":
        from agenttg.telegram import handlers as h

        return await h.on_status(deps), admin_sub_keyboard()
    if action == "blocked":
        return await blocked_text(deps)
    if action.startswith("unblock:"):
        target = _parse_int(action.split(":", 1)[1]) or 0
        if deps.settings_store is not None and target:
            await deps.settings_store.unblock(target)
            await _audit(deps, uid, "admin_unblock", target)
        return await blocked_text(deps)
    if action == "grant":
        deps.user_state.setdefault(uid, {})["awaiting_admin_grant"] = True
        return (
            "⭐ افزودن اعتبار دستی\n\nآیدی عددی کاربر و مقدار را بفرست:\n"
            "<آیدی> <مقدار> [دلیل]\nمثلاً: 123456789 10 هدیه",
            admin_sub_keyboard(),
        )
    if action == "block":
        deps.user_state.setdefault(uid, {})["awaiting_admin_block"] = True
        return (
            "🚫 مسدود کردن کاربر\n\nآیدی عددی کاربر را بفرست (دلیل اختیاری است):",
            admin_sub_keyboard(),
        )
    if action == "wipe":
        deps.user_state.setdefault(uid, {})["awaiting_admin_wipe"] = True
        return (
            "🗑 پاک‌سازی دادهٔ کاربر\n\nآیدی عددی کاربر را بفرست؛ حافظه، اسناد، "
            "یادآورها، صداها، تصاویر، گفتگوها، بازخورد، مصرف و تنظیماتش حذف و "
            "موجودی‌اش صفر می‌شود:",
            admin_sub_keyboard(),
        )
    return await panel_text(deps), admin_keyboard(role)


def _is_numeric_id(text: str) -> int | None:
    clean = _to_ascii(text).strip()
    if clean.isdigit() and len(clean) >= 5:
        try:
            return int(clean)
        except ValueError:
            return None
    return None


async def handle_admin_text(
    deps: Deps, bot, admin_id: int, chat_id: int, text: str, aliases=None
) -> str | tuple[str, InlineKeyboardMarkup] | None:
    """پردازش پیام ورودیِ در انتظار پنل مدیریت/پشتیبانی؛ بدون انتظار None برمی‌گرداند."""
    state = deps.user_state.get(admin_id) or {}
    if state.get("admin_promo_draft"):
        if not is_admin(deps.settings, admin_id):
            return None
        from agenttg.telegram.promo_handlers import handle_promo_text

        return await handle_promo_text(deps, admin_id, chat_id, text)
    if "awaiting_ticket_reply" in state:
        if not is_staff(deps.settings, admin_id):
            return None
        return await handle_ticket_reply_input(deps, bot, admin_id, chat_id, text)

    body = (text or "").strip()
    wait_flag: str | None = None
    for candidate in (
        "awaiting_admin_search",
        "awaiting_admin_grant_target",
        "awaiting_admin_block_target",
        "awaiting_admin_broadcast",
        "awaiting_admin_model",
        "awaiting_admin_grant",
        "awaiting_admin_block",
        "awaiting_admin_wipe",
    ):
        if state.get(candidate):
            wait_flag = candidate
            break
    if wait_flag is None:
        if is_admin(deps.settings, admin_id):
            direct_id = _is_numeric_id(body)
            if direct_id is not None:
                return await _profile_card(deps, direct_id, viewer_is_admin=True)
        return None
    pending_target = state.get(wait_flag)
    state.pop(wait_flag, None)
    if not is_admin(deps.settings, admin_id):
        return _denied_owner()
    if body.lower() in _CANCEL_TOKENS:
        if wait_flag == "awaiting_admin_broadcast":
            state.pop("admin_broadcast_draft", None)
            state.pop("admin_broadcast_segment", None)
        return "❎ عملیات لغو شد؛ به پنل مدیریت برگشتی."
    if wait_flag == "awaiting_admin_search":
        direct_id = _is_numeric_id(body)
        if direct_id is not None:
            return await _profile_card(deps, direct_id, viewer_is_admin=True)
        results = await search_users(deps, body)
        return await _search_results_page(deps, body, results)
    if wait_flag == "awaiting_admin_grant_target":
        try:
            target = int(pending_target)
        except (TypeError, ValueError):
            target = 0
        if target <= 0:
            return "⚠️ شناسهٔ کاربر نامعتبر است.", admin_sub_keyboard()
        return await _grant_target(deps, admin_id, target, body)
    if wait_flag == "awaiting_admin_block_target":
        try:
            target = int(pending_target)
        except (TypeError, ValueError):
            target = 0
        if target <= 0:
            return "⚠️ شناسهٔ کاربر نامعتبر است.", admin_sub_keyboard()
        return await _block_target(deps, admin_id, target, body)
    if wait_flag == "awaiting_admin_broadcast":
        segment = str(state.get("admin_broadcast_segment") or "all")
        if segment not in SEGMENTS:
            segment = "all"
        if not body:
            return "⚠️ متن پیام خالی است؛ دوباره بفرست یا /cancel بزن."
        state["admin_broadcast_draft"] = {"text": body, "segment": segment}
        recipients = await segment_user_ids(deps, segment, exclude=admin_id)
        preview_text = _clip(body, 3500)
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "✅ ارسال", callback_data="admin:broadcast_confirm"
                    ),
                    InlineKeyboardButton(
                        "❌ لغو", callback_data="admin:broadcast_cancel"
                    ),
                ],
                [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
                back_row(),
            ]
        )
        return (
            f"📣 پیش‌نمایش پیام همگانی\n\n"
            f"🎯 سگمنت: {_segment_label(segment)}\n"
            f"👥 گیرندگان: {_fa(len(recipients))}\n\n"
            f"{preview_text}",
            markup,
        )
    if wait_flag == "awaiting_admin_model":
        from agenttg.telegram import handlers as h

        spec = body.split()[0] if body else ""
        result = await h.on_model_set(deps, spec, admin_id)
        if result.startswith("🤖"):
            await _audit(deps, admin_id, "model_change", spec)
        return result
    if wait_flag == "awaiting_admin_grant":
        return await _grant(deps, admin_id, body)
    if wait_flag == "awaiting_admin_block":
        return await _block(deps, admin_id, body)
    return await _wipe(deps, admin_id, body, aliases)
