"""پنل مدیریت مالک داخل خود ربات (کنترل کامل بدون نیاز به مینی‌اپ وب).

روی نصب‌هایی که وب‌اپ ندارند (مثل Altare) تنها سطح کنترل ادمین همین‌جاست؛
همهٔ مسیرها مالک‌محورند و برای غیرمالک پیام ⛔ می‌آید.
"""
from __future__ import annotations

import asyncio
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import RetryAfter

from agenttg.agent import Deps
from agenttg.telegram.account_handlers import erase_user_data
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import back_row
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)

_FLAGS = (
    "awaiting_admin_grant",
    "awaiting_admin_broadcast",
    "awaiting_admin_block",
    "awaiting_admin_wipe",
)
_CANCEL_TOKENS = frozenset({"لغو", "انصراف", "cancel", "/cancel"})


def clear_admin_pending(deps: Deps, admin_id: int) -> None:
    """هر درخواست نیمه‌کارهٔ پنل مدیریت را لغو می‌کند (مثلاً وقتی مالک پنل را باز می‌کند)."""
    state = deps.user_state.get(admin_id)
    if not state:
        return
    for flag in _FLAGS:
        state.pop(flag, None)


def _fa(n) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📊 وضعیت سرویس", callback_data="admin:status"),
                InlineKeyboardButton("👥 کاربران و اعتبار", callback_data="admin:users"),
            ],
            [
                InlineKeyboardButton("⭐ افزودن اعتبار", callback_data="admin:grant"),
                InlineKeyboardButton("📈 مصرف ۷ روزه", callback_data="admin:usage"),
            ],
            [
                InlineKeyboardButton("📜 آخرین اکشن‌ها", callback_data="admin:audit"),
                InlineKeyboardButton("📣 پیام همگانی", callback_data="admin:broadcast"),
            ],
            [
                InlineKeyboardButton("📊 تحلیل و رشد", callback_data="admin:analytics"),
                InlineKeyboardButton("📊 بازخورد کاربران", callback_data="admin:feedback"),
            ],
            [
                InlineKeyboardButton("🚫 کاربران مسدود", callback_data="admin:blocked"),
                InlineKeyboardButton("🗑 پاک‌سازی دادهٔ کاربر", callback_data="admin:wipe"),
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
    users = await deps.credits.list_balances(1000) if deps.credits is not None else []
    blocked = await deps.settings_store.list_blocked(1000) if deps.settings_store is not None else []
    stats = await _known_stats(deps)
    webapp = "فعال" if deps.settings.webapp.enabled else "غیرفعال — کنترل کامل از همین پنل"
    return (
        "🛡 پنل مدیریت\n\n"
        f"مدل اصلی: {deps.settings.models.main}\n"
        f"مدل کمکی: {deps.settings.models.utility}\n"
        f"👥 کاربران شناخته‌شده: {_fa(stats['total'])} (فعال ۲۴س: {_fa(stats['active_24h'])})\n"
        f"کاربران دارای حساب اعتبار: {_fa(len(users))}\n"
        f"کاربران مسدود: {_fa(len(blocked))}\n"
        f"حالت صوتی پیش‌فرض: {deps.settings.voice.mode}\n"
        f"پنل وب: {webapp}\n\n"
        "یک بخش را انتخاب کن:"
    )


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
                    callback_data=f"admin:unblock:{row['user_id']}",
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


async def _grant(deps: Deps, admin_id: int, body: str) -> str:
    parts = body.split()
    if len(parts) < 2:
        return "فرمت درست: <آیدی عددی کاربر> <مقدار اعتبار> [دلیل]\nمثلاً: 123456789 10 هدیه"
    try:
        target = int(parts[0])
        amount = int(parts[1])
    except ValueError:
        return "آیدی و مقدار باید عددی باشند."
    if not 1 <= amount <= 10000:
        return "مقدار اعتبار باید بین ۱ تا ۱۰۰۰۰ باشد."
    if deps.credits is None:
        return "سامانهٔ اعتبار در این نصب فعال نیست."
    reason = " ".join(parts[2:])[:60] or "grant"
    balance = await deps.credits.add(target, amount, f"admin:{admin_id}:{reason}")
    await _audit(deps, admin_id, "admin_credit", target, params=f"+{amount} {reason}")
    return f"✅ {_fa(amount)} اعتبار به کاربر {_fa(target)} اضافه شد.\n⭐ موجودی جدید: {_fa(balance)}"


async def _broadcast(deps: Deps, bot, admin_id: int, body: str) -> str:
    if not body:
        return "متن پیام همگانی خالی است؛ دوباره از پنل امتحان کن."
    recipients = set(deps.settings.bot.admin_ids) | set(deps.settings.bot.allowed_user_ids)
    if deps.credits is not None:
        recipients |= {row["user_id"] for row in await deps.credits.list_balances(500)}
    store = deps.settings_store
    if store is not None:
        if hasattr(store, "list_known_users"):
            try:
                recipients |= set(await store.list_known_users())
            except Exception as exc:
                logger.debug("broadcast known users load failed: %s", exc)
        try:
            recipients -= {row["user_id"] for row in await store.list_blocked(100000)}
        except Exception as exc:
            logger.debug("broadcast blocked load failed: %s", exc)
    recipients.discard(admin_id)
    text = f"📣 پیام مدیریت:\n\n{body[:3500]}"
    sent = failed = 0
    for uid in sorted(recipients):
        for attempt in (1, 2):
            try:
                await bot.send_message(uid, text)
                sent += 1
                break
            except RetryAfter as exc:
                if attempt == 1:
                    delay = exc.retry_after
                    delay = delay.total_seconds() if hasattr(delay, "total_seconds") else float(delay)
                    await asyncio.sleep(delay)
                    continue
                failed += 1
            except Exception:
                failed += 1
                break
    await _audit(deps, admin_id, "admin_broadcast", "all", params=f"sent={sent} failed={failed}")
    return f"📣 پیام همگانی فرستاده شد.\n✅ موفق: {_fa(sent)} · ❌ ناموفق: {_fa(failed)}"


async def _block(deps: Deps, admin_id: int, body: str) -> str:
    parts = body.split(maxsplit=1)
    try:
        target = int(parts[0])
    except (ValueError, IndexError):
        return "آیدی عددی کاربر را بفرست؛ مثلاً: 123456789"
    if is_admin(deps.settings, target):
        return "⛔ نمی‌توانی مالک یا ادمین ربات را مسدود کنی."
    if deps.settings_store is None:
        return "سامانهٔ تنظیمات در این نصب فعال نیست."
    reason = parts[1] if len(parts) > 1 else ""
    await deps.settings_store.block(target, reason)
    await _audit(deps, admin_id, "admin_block", target, params=reason)
    return f"🚫 کاربر {_fa(target)} مسدود شد و دیگر نمی‌تواند از ربات استفاده کند."


async def _wipe(deps: Deps, admin_id: int, body: str, aliases) -> str:
    try:
        target = int(body.split()[0])
    except (ValueError, IndexError):
        return "آیدی عددی کاربر را بفرست؛ مثلاً: 123456789"
    if is_admin(deps.settings, target):
        return "⛔ دادهٔ مالک یا ادمین قابل پاک‌سازی از پنل نیست."
    counts = await wipe_user_data(deps, target, aliases=aliases)
    await _audit(deps, admin_id, "admin_wipe", target, params=str(counts))
    return (
        f"🗑 داده‌های کاربر {_fa(target)} پاک شد:\n"
        f"• حافظه: {_fa(counts['memories'])} · سند: {_fa(counts['documents'])} · "
        f"یادآور: {_fa(counts['reminders'])}\n"
        f"• صدا: {_fa(counts['voice_assets'])} · تصویر: {_fa(counts.get('image_assets', 0))} · "
        f"علیاس: {_fa(counts['aliases'])} · بازخورد: {_fa(counts.get('feedback', 0))}\n"
        f"• گفتگو: {_fa(counts.get('threads', 0))} · ژورنال گروه: "
        f"{_fa(counts.get('journal_messages', 0))} · رکورد مصرف: {_fa(counts.get('usage_rows', 0))}\n"
        f"• تنظیمات حذف شد: {'بله' if counts['settings'] else 'خیر'} · "
        f"موجودی صفر شد: {'بله' if counts['credits_zeroed'] else 'خیر'}\n"
        "توجه: گردش اعتبار (ledger) برای حسابداری نگه داشته می‌شود."
    )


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


async def handle_admin_text(deps: Deps, bot, admin_id: int, chat_id: int, text: str, aliases=None) -> str | None:
    """پردازش پیام ورودیِ در انتظار پنل مدیریت؛ اگر چیزی در انتظار نباشد None برمی‌گرداند."""
    state = deps.user_state.get(admin_id, {})
    flag = next((name for name in _FLAGS if state.get(name)), None)
    if flag is None:
        return None
    state.pop(flag, None)
    if not is_admin(deps.settings, admin_id):
        return None
    # امکان لغو با «لغو/انصراف» یا /cancel تا پیام بعدی به‌اشتباه مصرف نشود.
    body = (text or "").strip()
    if body.lower() in _CANCEL_TOKENS:
        return "❎ عملیات لغو شد؛ به پنل مدیریت برگشتی."
    if flag == "awaiting_admin_grant":
        return await _grant(deps, admin_id, body)
    if flag == "awaiting_admin_broadcast":
        return await _broadcast(deps, bot, admin_id, body)
    if flag == "awaiting_admin_block":
        return await _block(deps, admin_id, body)
    return await _wipe(deps, admin_id, body, aliases)
