"""Telegram Stars top-up + credit balance (commercial metering)."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice

from agenttg.agent import Deps
from agenttg.economy import PACKAGES
from agenttg.telegram.keyboards import back_row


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
    lines = [f"⭐ اعتبار شما: {balance} واحد"]
    if rows:
        lines.append("\nآخرین تراکنش‌ها:")
        for row in rows:
            sign = "+" if row["delta"] > 0 else ""
            lines.append(f"• {sign}{row['delta']} — {row['reason']}")
    lines.append("\nبرای خرید اعتبار /buy را بزن.")
    return "\n".join(lines)


async def on_buy(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "⭐ خرید اعتبار با Telegram Stars\n\n"
        "پرداخت امن و آنی؛ اعتبار بلافاصله پس از پرداخت به موجودی‌ات اضافه می‌شود.\n"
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
    if payload.startswith("credits:") and payload.split(":", 1)[1] in PACKAGES:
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
    if charge_id and hasattr(deps.credits, "add_payment_once"):
        balance, credited = await deps.credits.add_payment_once(
            user_id, package["credits"], f"stars:{key}:{user_id}:{charge_id}"
        )
        if not credited:
            return f"✅ این پرداخت قبلاً ثبت شده است.\n⭐ موجودی: {balance}"
        return f"✅ پرداخت انجام شد. {package['credits']} اعتبار اضافه شد.\n⭐ موجودی: {balance}"
    balance = await deps.credits.add(user_id, package["credits"], f"stars:{key}")
    return f"✅ پرداخت انجام شد. {package['credits']} اعتبار اضافه شد.\n⭐ موجودی: {balance}"
