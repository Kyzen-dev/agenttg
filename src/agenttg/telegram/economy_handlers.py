"""Telegram Stars top-up + credit balance (commercial metering)."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice

from agenttg.agent import Deps
from agenttg.economy import PACKAGES
from agenttg.telegram.keyboards import back_row

_REASON_LABELS = {
    "welcome": "هدیهٔ شروع",
    "referral_welcome": "هدیهٔ دعوت",
    "image": "ساخت تصویر",
    "image_edit": "ویرایش تصویر",
    "tts": "تبدیل متن به صدا",
    "stt": "رونویسی صوتی",
    "self:delete": "حذف حساب",
    "admin:wipe": "پاک‌سازی توسط مدیریت",
}


def _fa(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _reason_label(reason: str) -> str:
    if reason in _REASON_LABELS:
        return _REASON_LABELS[reason]
    if reason.startswith("stars:"):
        return "خرید اعتبار با Stars"
    if reason.startswith("refund:"):
        return "بازگشت اعتبار"
    if reason.startswith("referral:"):
        return "هدیهٔ دعوت دوست"
    if reason.startswith("admin:"):
        return "هدیهٔ مدیریت"
    return reason


def buy_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{pkg['title']} · {pkg['stars']} ⭐", callback_data=f"buy:{key}")]
        for key, pkg in PACKAGES.items()
    ]
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


async def on_balance(deps: Deps, user_id: int) -> str:
    balance = await deps.credits.balance(user_id) if deps.credits is not None else 0
    rows = await deps.credits.history(user_id, 5) if deps.credits is not None else []
    lines = [f"⭐ اعتبار شما: {_fa(balance)} واحد"]
    if rows:
        lines.append("\nآخرین تراکنش‌ها:")
        for row in rows:
            delta = int(row["delta"])
            sign = "+" if delta > 0 else "-"
            lines.append(f"• {sign}{_fa(abs(delta))} — {_reason_label(row['reason'])}")
    else:
        lines.append("\nهنوز تراکنشی نداری؛ با اولین /start اعتبار هدیه دریافت می‌کنی.")
    lines.append("\nبرای خرید اعتبار /buy را بزن.")
    return "\n".join(lines)


async def on_buy(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "⭐ خرید اعتبار با Telegram Stars\n\n"
        "پرداخت امن و آنی؛ اعتبار بلافاصله پس از پرداخت به موجودی‌ات اضافه می‌شود و منقضی نمی‌شود.\n"
        "تصویر، صدا و رونویسی هر کدام ۱ اعتبار مصرف می‌کنند."
    )
    return text, buy_keyboard()


async def send_package_invoice(bot, chat_id: int, package_key: str) -> bool:
    package = PACKAGES.get(package_key)
    if package is None:
        return False
    await bot.send_invoice(
        chat_id=chat_id,
        title=package["title"],
        description=package["desc"],
        payload=f"credits:{package_key}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=package["title"], amount=package["stars"])],
    )
    return True


async def answer_pre_checkout(query) -> None:
    payload = query.invoice_payload or ""
    key = payload.split(":", 1)[1] if payload.startswith("credits:") else ""
    package = PACKAGES.get(key)
    valid = package is not None
    if valid:
        currency = getattr(query, "currency", None)
        if currency is not None and currency != "XTR":
            valid = False
        total_amount = getattr(query, "total_amount", None)
        if total_amount is not None:
            try:
                if int(total_amount) != int(package["stars"]):
                    valid = False
            except (TypeError, ValueError):
                valid = False
    if valid:
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message="بستهٔ نامعتبر است.")


async def apply_successful_payment(deps: Deps, user_id: int, payment) -> str:
    payload = payment.invoice_payload or ""
    if not payload.startswith("credits:"):
        return "⚠️ پرداخت دریافت شد اما بستهٔ آن شناسایی نشد."
    key = payload.split(":", 1)[1]
    package = PACKAGES.get(key)
    if package is None:
        return "⚠️ بستهٔ نامعتبر؛ با پشتیبانی تماس بگیر."
    if deps.credits is None:
        return "⚠️ سامانهٔ اعتبار آماده نیست."
    # ثبت یکتای پرداخت: اگر تلگرام رویداد successful_payment را دوباره بفرستد،
    # اعتبار دوباره اضافه نمی‌شود.
    charge_id = (
        getattr(payment, "telegram_payment_charge_id", "")
        or getattr(payment, "provider_payment_charge_id", "")
        or ""
    )
    if hasattr(deps.credits, "add_payment_once"):
        # حتی اگر شناسهٔ پرداخت خالی باشد، از یک کلید قطعیِ یکتا استفاده می‌کنیم تا
        # رویداد تکراری همان کاربر/بسته دوباره اعتبار اضافه نکند.
        unique = charge_id or f"no-charge-{getattr(payment, 'successful_payment_id', '') or 'unknown'}"
        balance, credited = await deps.credits.add_payment_once(
            user_id, package["credits"], f"stars:{key}:{user_id}:{unique}"
        )
        if not credited:
            return f"✅ این پرداخت قبلاً ثبت شده است.\n⭐ موجودی: {_fa(balance)}"
        return f"✅ پرداخت انجام شد. {_fa(package['credits'])} اعتبار اضافه شد.\n⭐ موجودی: {_fa(balance)}"
    balance = await deps.credits.add(user_id, package["credits"], f"stars:{key}:{user_id}:{charge_id}")
    return f"✅ پرداخت انجام شد. {_fa(package['credits'])} اعتبار اضافه شد.\n⭐ موجودی: {_fa(balance)}"
