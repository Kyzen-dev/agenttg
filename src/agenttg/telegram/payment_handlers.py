"""Telegram UI + callbacks for alternative payment methods (card, online gateway, USDT)."""
from __future__ import annotations

import logging
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.economy import PACKAGES
from agenttg.payments import (
    format_card_number,
    format_toman,
    format_usdt,
    gateway_from_settings,
    notify_order_paid,
    poll_crypto,
    settle_order,
    verify_online_order,
)
from agenttg.telegram.auth import is_admin

logger = logging.getLogger(__name__)

METHOD_LABELS = {
    "card": "💳 کارت‌به‌کارت",
    "online": "🌐 درگاه آنلاین",
    "crypto": "₿ USDT-TRC20",
}

STATUS_LABELS = {
    "pending": "⏳ در انتظار پرداخت",
    "awaiting_review": "📝 در انتظار بررسی",
    "paid": "✅ پرداخت‌شده",
    "expired": "⌛ منقضی",
    "canceled": "❌ لغوشده",
    "failed": "⚠️ ناموفق",
}

_PROVIDER_LABELS = {"zarinpal": "زرین‌پال", "zibal": "زیبال"}


def _fa(value) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _back_buy_row() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton("🏠 بازگشت به خرید اعتبار", callback_data="nav:economy")]


def _methods_back_row(package_key: str) -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton("↩️ روش‌های دیگر", callback_data=f"pay:pick:{package_key}")]


def method_available(settings, method: str) -> bool:
    p = settings.payments
    if method == "card":
        return bool(p.card_ready)
    if method == "online":
        return bool(p.online_ready)
    if method == "crypto":
        return bool(p.crypto_ready)
    return False


def method_unavailable_message(settings, method: str) -> str:
    if method == "card":
        return (
            "💳 پرداخت کارت‌به‌کارت هنوز فعال نشده است.\n"
            "برای فعال‌سازی، شمارهٔ کارت مقصد را در PAY_CARD_NUMBER تنظیم کن "
            "(و برای تأیید خودکار، ایمیل پیامک‌های بانک با PAY_IMAP_* یا وب‌هوک)."
        )
    if method == "online":
        return (
            "🌐 درگاه پرداخت آنلاین هنوز پیکربندی نشده است.\n"
            "برای فعال‌سازی زرین‌پال/زیبال، PAY_ONLINE_PROVIDER، PAY_ONLINE_MERCHANT_ID و "
            "PAY_ONLINE_CALLBACK_URL را تنظیم کن."
        )
    if method == "crypto":
        return (
            "₿ پرداخت USDT-TRC20 هنوز فعال نشده است.\n"
            "برای فعال‌سازی، آدرس کیف پول TRC20 را در PAY_TRON_ADDRESS تنظیم کن "
            "(کلید اختیاری PAY_TRON_API_KEY برای سرعت بیشتر)."
        )
    return "این روش پرداخت در دسترس نیست."


def methods_keyboard(package_key: str, settings) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for method in ("card", "online", "crypto"):
        title = METHOD_LABELS[method]
        if method_available(settings, method):
            rows.append(
                [InlineKeyboardButton(title, callback_data=f"pay:{method}:{package_key}")]
            )
        else:
            rows.append(
                [InlineKeyboardButton(f"{title} — غیرفعال", callback_data=f"pay:off:{method}")]
            )
    rows.append(
        [
            InlineKeyboardButton(
                "⭐ خرید با Telegram Stars", callback_data=f"buy:{package_key}"
            )
        ]
    )
    rows.append(_back_buy_row())
    return InlineKeyboardMarkup(rows)


async def on_payment_pick(deps: Deps, package_key: str) -> tuple[str, InlineKeyboardMarkup]:
    package = PACKAGES.get(package_key)
    if package is None:
        return "⚠️ بستهٔ نامعتبر است.", InlineKeyboardMarkup([_back_buy_row()])
    settings = deps.settings
    available = [m for m in ("card", "online", "crypto") if method_available(settings, m)]
    text = (
        f"💳 پرداخت اعتبار — {package['title']}\n\n"
        f"🎁 اعتبار: {_fa(package['credits'])} واحد\n"
        f"💵 قیمت: {format_toman(package['toman'])} تومان · {format_usdt(package['usdt'])} USDT · "
        f"{_fa(package['stars'])} Stars\n\n"
    )
    if available:
        text += (
            "روش پرداخت را انتخاب کن:\n"
            "• کارت‌به‌کارت: واریز مبلغ دقیق به کارت مقصد با تأیید خودکار پیامک بانک\n"
            "• درگاه آنلاین: زرین‌پال/زیبال (پرداخت با کارت‌های شتاب)\n"
            "• USDT-TRC20: واریز مستقیم رمزارز به کیف پول\n\n"
            "روش‌های غیرفعال هنوز پیکربندی نشده‌اند و با راهنما نمایش داده می‌شوند."
        )
    else:
        text += (
            "⚠️ روش‌های پرداخت جایگزین هنوز فعال نشده‌اند؛ می‌توانی همین حالا با "
            "Telegram Stars خرید کنی."
        )
    return text, methods_keyboard(package_key, settings)


async def on_pay_card(deps: Deps, uid: int, chat_id: int, package_key: str) -> tuple[str, InlineKeyboardMarkup]:
    package = PACKAGES.get(package_key)
    store = getattr(deps, "payments", None)
    if package is None:
        return "⚠️ بستهٔ نامعتبر است.", InlineKeyboardMarkup([_back_buy_row()])
    if store is None or not method_available(deps.settings, "card"):
        return (
            method_unavailable_message(deps.settings, "card"),
            InlineKeyboardMarkup([_methods_back_row(package_key), _back_buy_row()]),
        )
    p = deps.settings.payments
    order = await store.create_order(
        user_id=uid,
        chat_id=chat_id,
        package=package_key,
        credits=int(package["credits"]),
        method="card",
        amount_toman=int(package["toman"]),
        ttl_minutes=int(p.card_order_ttl_minutes or 30),
    )
    order_id = order["order_id"]
    card_line = format_card_number(p.card_number)
    lines = [
        f"💳 پرداخت کارت‌به‌کارت — {package['title']}",
        "",
        "مبلغ دقیق قابل پرداخت:",
        f"👉 {format_toman(order['amount_toman'])} تومان",
        "",
        "شماره کارت مقصد:",
        card_line,
    ]
    if p.card_holder:
        lines.append(f"به نام: {p.card_holder}")
    if p.card_bank:
        lines.append(f"بانک: {p.card_bank}")
    lines += [
        "",
        "⚠️ دقیقاً همین مبلغ را واریز کن؛ چند تومان اختلاف باعث شناسایی خودکار نمی‌شود و "
        "نیاز به بررسی دستی دارد.",
        "پس از واریز، معمولاً ظرف چند ثانیه تا چند دقیقه به‌صورت خودکار تأیید و اعتبار اضافه می‌شود.",
        "اگر کد پیگیری گرفتی، با دکمهٔ «ثبت کد پیگیری» بفرست تا سریع‌تر بررسی شود.",
        "",
        f"شناسهٔ سفارش: {order_id}",
        f"مهلت پرداخت: {_fa(p.card_order_ttl_minutes or 30)} دقیقه",
    ]
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📝 ثبت کد پیگیری", callback_data=f"pay:track:{order_id}"),
                InlineKeyboardButton("🔄 بررسی پرداخت", callback_data=f"pay:check:{order_id}"),
            ],
            [
                InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
                InlineKeyboardButton("↩️ روش‌های دیگر", callback_data=f"pay:pick:{package_key}"),
            ],
            _back_buy_row(),
        ]
    )
    return "\n".join(lines), markup


async def on_pay_online(deps: Deps, uid: int, chat_id: int, package_key: str) -> tuple[str, InlineKeyboardMarkup]:
    package = PACKAGES.get(package_key)
    store = getattr(deps, "payments", None)
    if package is None:
        return "⚠️ بستهٔ نامعتبر است.", InlineKeyboardMarkup([_back_buy_row()])
    if store is None or not method_available(deps.settings, "online"):
        return (
            method_unavailable_message(deps.settings, "online"),
            InlineKeyboardMarkup([_methods_back_row(package_key), _back_buy_row()]),
        )
    p = deps.settings.payments
    gateway = gateway_from_settings(deps.settings)
    if gateway is None:
        return (
            method_unavailable_message(deps.settings, "online"),
            InlineKeyboardMarkup([_methods_back_row(package_key), _back_buy_row()]),
        )
    order = await store.create_order(
        user_id=uid,
        chat_id=chat_id,
        package=package_key,
        credits=int(package["credits"]),
        method="online",
        amount_toman=int(package["toman"]),
        ttl_minutes=int(p.online_order_ttl_minutes or 30),
        provider=gateway.provider,
    )
    order_id = order["order_id"]
    try:
        payment_url, authority = await gateway.request(
            order_id=order_id,
            amount_toman=int(package["toman"]),
            description=f"خرید {package['title']} — AgentTg",
        )
    except Exception as exc:
        logger.warning("online gateway request failed: %s", exc)
        await store.set_status(order_id, "failed")
        message = str(exc) if "درگاه" in str(exc) or "ناموفق" in str(exc) else (
            "ارتباط با درگاه برقرار نشد؛ کمی بعد دوباره تلاش کن."
        )
        return (
            "⚠️ ساخت تراکنش آنلاین ناموفق بود.\n" + message,
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔄 تلاش دوباره", callback_data=f"pay:online:{package_key}")],
                    _methods_back_row(package_key),
                    _back_buy_row(),
                ]
            ),
        )
    await store.update_order(order_id, authority=authority, payment_url=payment_url)
    provider_label = _PROVIDER_LABELS.get(gateway.provider, gateway.provider)
    text = (
        f"🌐 پرداخت آنلاین — {package['title']}\n\n"
        f"مبلغ: {format_toman(package['toman'])} تومان\n"
        f"درگاه: {provider_label}\n"
        f"شناسهٔ سفارش: {order_id}\n\n"
        "روی دکمهٔ «پرداخت آنلاین» بزن. پس از تکمیل پرداخت، درگاه تو را برمی‌گرداند؛ "
        "سپس با دکمهٔ «بررسی پرداخت» (یا به‌صورت خودکار) اعتبار اضافه می‌شود."
    )
    markup = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🌐 پرداخت آنلاین", url=payment_url)],
            [
                InlineKeyboardButton("🔄 بررسی پرداخت", callback_data=f"pay:check:{order_id}"),
                InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
            ],
            _methods_back_row(package_key),
            _back_buy_row(),
        ]
    )
    return text, markup


async def on_pay_crypto(deps: Deps, uid: int, chat_id: int, package_key: str) -> tuple[str, InlineKeyboardMarkup]:
    package = PACKAGES.get(package_key)
    store = getattr(deps, "payments", None)
    if package is None:
        return "⚠️ بستهٔ نامعتبر است.", InlineKeyboardMarkup([_back_buy_row()])
    if store is None or not method_available(deps.settings, "crypto"):
        return (
            method_unavailable_message(deps.settings, "crypto"),
            InlineKeyboardMarkup([_methods_back_row(package_key), _back_buy_row()]),
        )
    p = deps.settings.payments
    order = await store.create_order(
        user_id=uid,
        chat_id=chat_id,
        package=package_key,
        credits=int(package["credits"]),
        method="crypto",
        amount_toman=int(package["toman"]),
        amount_usdt=float(package["usdt"]),
        ttl_minutes=int(p.crypto_order_ttl_minutes or 60),
    )
    order_id = order["order_id"]
    text = (
        f"₿ پرداخت با USDT — {package['title']}\n\n"
        "مبلغ دقیق قابل ارسال (شبکه TRON/TRC20):\n"
        f"👉 {format_usdt(order['amount_usdt'])} USDT\n\n"
        "آدرس کیف پول (TRC20):\n"
        f"{p.crypto_trc20_address}\n\n"
        "⚠️ فقط USDT روی شبکهٔ TRON (TRC20) بفرست. ارسال با شبکهٔ دیگر (ERC20/BEP20) یا "
        "مبلغ متفاوت شناسایی نمی‌شود و ممکن است قابل بازیابی نباشد.\n"
        "پرداخت معمولاً پس از تأیید شبکه (۱۵ تا ۶۰ ثانیه) به‌صورت خودکار شناسایی می‌شود؛ "
        "می‌توانی «بررسی پرداخت» را هم بزنی.\n\n"
        f"شناسهٔ سفارش: {order_id}\n"
        f"مهلت پرداخت: {_fa(p.crypto_order_ttl_minutes or 60)} دقیقه"
    )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 بررسی پرداخت", callback_data=f"pay:check:{order_id}"),
                InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
            ],
            _methods_back_row(package_key),
            _back_buy_row(),
        ]
    )
    return text, markup


def _paid_text(order: dict, balance: int | None) -> str:
    package = PACKAGES.get(order.get("package", ""), {})
    credits = package.get("credits", order.get("credits", 0))
    lines = [
        "✅ پرداخت تأیید شد!",
        f"{_fa(credits)} اعتبار به حسابت اضافه شد.",
    ]
    if balance is not None:
        lines.append(f"⭐ موجودی فعلی: {_fa(balance)} اعتبار")
    return "\n".join(lines)


async def on_pay_check(deps: Deps, uid: int, order_id: str, bot=None) -> tuple[str, InlineKeyboardMarkup]:
    store = getattr(deps, "payments", None)
    if store is None:
        return "⚠️ سامانهٔ پرداخت آماده نیست.", InlineKeyboardMarkup([_back_buy_row()])
    order = await store.get(order_id)
    if order is None:
        return "⚠️ سفارش پیدا نشد.", InlineKeyboardMarkup([_back_buy_row()])
    if int(order["user_id"]) != int(uid) and not is_admin(deps.settings, uid):
        return "⛔ این سفارش متعلق به تو نیست.", InlineKeyboardMarkup([_back_buy_row()])
    status = order.get("status") or "pending"
    if status == "paid":
        balance = await deps.credits.balance(int(order["user_id"])) if deps.credits is not None else None
        return _paid_text(order, balance), InlineKeyboardMarkup([_back_buy_row()])
    if status == "canceled":
        return (
            "❌ این سفارش لغو شده است.",
            InlineKeyboardMarkup([_methods_back_row(order["package"]), _back_buy_row()]),
        )

    method = order.get("method")
    if method == "online":
        result = await verify_online_order(deps, order)
        if result.get("ok"):
            balance = result.get("balance")
            text = _paid_text(order, balance)
            return text, InlineKeyboardMarkup([_back_buy_row()])
        message = result.get("message") or "پرداخت هنوز تأیید نشده است."
        rows = []
        if order.get("payment_url"):
            rows.append([InlineKeyboardButton("🌐 پرداخت آنلاین", url=order["payment_url"])])
        rows.append(
            [
                InlineKeyboardButton("🔄 بررسی مجدد", callback_data=f"pay:check:{order_id}"),
                InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
            ]
        )
        rows.append(_back_buy_row())
        return (
            f"⏳ پرداخت آنلاین هنوز تأیید نشده است.\n\n{message}\n\n"
            "اگر مبلغ از حسابت کسر شده، چند لحظه صبر کن و دوباره «بررسی مجدد» را بزن. "
            "اگر مشکل ادامه داشت /support بزن.",
            InlineKeyboardMarkup(rows),
        )

    if method == "card":
        if status == "awaiting_review":
            text = (
                "📝 کد پیگیری ثبت شده و سفارش در صف بررسی است.\n"
                "تأیید خودکار پیامک بانک همچنان فعال است؛ در صورت نیاز ادمین بررسی می‌کند.\n\n"
                f"شناسهٔ سفارش: {order_id}"
            )
        elif status == "expired":
            text = (
                "⌛ مهلت این سفارش تمام شده است.\n"
                "اگر واریزی انجام داده‌ای، کد پیگیری را با /support بفرست؛ در غیر این صورت "
                "سفارش تازه بساز."
            )
        else:
            text = (
                "⏳ هنوز واریزی برای این سفارش شناسایی نشده است.\n"
                f"مبلغ دقیق: {format_toman(order.get('amount_toman') or 0)} تومان\n\n"
                "اگر واریز کرده‌ای، معمولاً ظرف چند ثانیه تا چند دقیقه به‌صورت خودکار تأیید "
                "می‌شود؛ کمی بعد دوباره «بررسی مجدد» را بزن.\n"
                f"شناسهٔ سفارش: {order_id}"
            )
        rows = [
            [
                InlineKeyboardButton("🔄 بررسی مجدد", callback_data=f"pay:check:{order_id}"),
                InlineKeyboardButton("📝 ثبت کد پیگیری", callback_data=f"pay:track:{order_id}"),
            ]
        ]
        if status in ("pending", "expired", "awaiting_review"):
            rows.append(
                [
                    InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
                    InlineKeyboardButton("↩️ روش‌های دیگر", callback_data=f"pay:pick:{order['package']}"),
                ]
            )
        rows.append(_back_buy_row())
        return text, InlineKeyboardMarkup(rows)

    if method == "crypto":
        try:
            await poll_crypto(deps, bot)
        except Exception as exc:
            logger.debug("crypto check poll failed: %s", exc)
        fresh = await store.get(order_id) or order
        if fresh.get("status") == "paid":
            balance = await deps.credits.balance(int(fresh["user_id"])) if deps.credits is not None else None
            return _paid_text(fresh, balance), InlineKeyboardMarkup([_back_buy_row()])
        if fresh.get("status") == "canceled":
            return (
                "❌ این سفارش لغو شده است.",
                InlineKeyboardMarkup([_methods_back_row(fresh["package"]), _back_buy_row()]),
            )
        text = (
            "⏳ تراکنش واریزی هنوز شناسایی نشده است.\n"
            f"مبلغ دقیق: {format_usdt(fresh.get('amount_usdt') or 0)} USDT\n"
            "آدرس (TRC20):\n"
            f"{deps.settings.payments.crypto_trc20_address}\n\n"
            "پس از تأیید تراکنش در شبکه، به‌صورت خودکار اعتبار اضافه می‌شود؛ گاهی چند ده ثانیه "
            "طول می‌کشد. کمی بعد دوباره «بررسی مجدد» را بزن.\n"
            f"شناسهٔ سفارش: {order_id}"
        )
        rows = [
            [
                InlineKeyboardButton("🔄 بررسی مجدد", callback_data=f"pay:check:{order_id}"),
                InlineKeyboardButton("❌ لغو پرداخت", callback_data=f"pay:cancel:{order_id}"),
            ],
            _methods_back_row(fresh["package"]),
            _back_buy_row(),
        ]
        return text, InlineKeyboardMarkup(rows)

    return "⚠️ روش پرداخت سفارش نامشخص است.", InlineKeyboardMarkup([_back_buy_row()])


async def on_pay_cancel(deps: Deps, uid: int, order_id: str) -> tuple[str, InlineKeyboardMarkup]:
    store = getattr(deps, "payments", None)
    if store is None:
        return "⚠️ سامانهٔ پرداخت آماده نیست.", InlineKeyboardMarkup([_back_buy_row()])
    order = await store.get(order_id)
    if order is None:
        return "⚠️ سفارش پیدا نشد.", InlineKeyboardMarkup([_back_buy_row()])
    if int(order["user_id"]) != int(uid) and not is_admin(deps.settings, uid):
        return "⛔ این سفارش متعلق به تو نیست.", InlineKeyboardMarkup([_back_buy_row()])
    if order.get("status") == "paid":
        return (
            "✅ این سفارش قبلاً پرداخت شده و قابل لغو نیست.",
            InlineKeyboardMarkup([_back_buy_row()]),
        )
    changed = await store.cancel_order(order_id, int(order["user_id"]))
    if changed:
        text = "❌ سفارش لغو شد. اگر قبلاً واریزی انجام داده‌ای، کد پیگیری را با /support بفرست."
    else:
        text = "⚠️ این سفارش قابل لغو نیست."
    return text, InlineKeyboardMarkup([_back_buy_row()])


async def on_pay_track_prompt(deps: Deps, uid: int, order_id: str) -> tuple[str, InlineKeyboardMarkup]:
    store = getattr(deps, "payments", None)
    if store is None:
        return "⚠️ سامانهٔ پرداخت آماده نیست.", InlineKeyboardMarkup([_back_buy_row()])
    order = await store.get(order_id)
    if order is None:
        return "⚠️ سفارش پیدا نشد.", InlineKeyboardMarkup([_back_buy_row()])
    if int(order["user_id"]) != int(uid):
        return "⛔ این سفارش متعلق به تو نیست.", InlineKeyboardMarkup([_back_buy_row()])
    if order.get("method") != "card":
        return "این دکمه فقط برای پرداخت کارت‌به‌کارت است.", InlineKeyboardMarkup([_back_buy_row()])
    if order.get("status") == "paid":
        return (
            "✅ این سفارش قبلاً تأیید شده است.",
            InlineKeyboardMarkup([_back_buy_row()]),
        )
    if order.get("status") == "canceled":
        return (
            "❌ این سفارش لغو شده است؛ برای پرداخت دوباره سفارش تازه بساز.",
            InlineKeyboardMarkup([_methods_back_row(order["package"]), _back_buy_row()]),
        )
    state = deps.user_state.setdefault(uid, {})
    state["awaiting_payment_track"] = order_id
    text = (
        "📝 ثبت کد پیگیری\n\n"
        "کد پیگیری / شمارهٔ سند واریز (یا ۴ رقم آخر کارت مبدأ) را در یک پیام بفرست.\n"
        "این کد فقط برای بررسی سریع‌تر ادمین است؛ تأیید خودکار پیامک بانک همچنان انجام می‌شود.\n\n"
        f"شناسهٔ سفارش: {order_id}\n"
        "برای انصراف، /cancel یا دکمهٔ زیر را بزن."
    )
    markup = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("↩️ بازگشت به وضعیت سفارش", callback_data=f"pay:check:{order_id}")],
            _back_buy_row(),
        ]
    )
    return text, markup


async def on_pending_payment_track(deps: Deps, uid: int, text: str, bot=None) -> str:
    state = deps.user_state.setdefault(uid, {})
    order_id = state.pop("awaiting_payment_track", None)
    store = getattr(deps, "payments", None)
    if store is None or not order_id:
        return "⚠️ سفارش فعالی برای ثبت کد پیگیری پیدا نشد."
    order = await store.get(str(order_id))
    if order is None or int(order["user_id"]) != int(uid):
        return "⚠️ سفارش پیدا نشد."
    if order.get("status") == "paid":
        return "✅ این سفارش قبلاً تأیید شده است."
    if order.get("status") == "canceled":
        return "❌ این سفارش لغو شده است؛ لطفاً سفارش تازه بساز."
    code = re.sub(r"\s+", " ", (text or "").strip())[:80]
    if len(code) < 3:
        state["awaiting_payment_track"] = str(order_id)
        return "کد پیگیری خیلی کوتاه است؛ لطفاً کد کامل‌تر (مثلاً ۶ رقم) را بفرست یا /cancel بزن."
    await store.update_order(str(order_id), track_code=code, status="awaiting_review")
    package = PACKAGES.get(order.get("package", ""), {})
    if bot is not None:
        for admin_id in deps.settings.bot.admin_ids:
            try:
                await bot.send_message(
                    int(admin_id),
                    "🔔 پرداخت کارت‌به‌کارت در انتظار بررسی\n\n"
                    f"سفارش: {order_id}\n"
                    f"کاربر: {uid}\n"
                    f"بسته: {package.get('title', order.get('package'))}\n"
                    f"مبلغ: {format_toman(order.get('amount_toman') or 0)} تومان\n"
                    f"کد پیگیری کاربر: {code}",
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "✅ تأیید و شارژ", callback_data=f"pay:admin_ok:{order_id}"
                                ),
                                InlineKeyboardButton(
                                    "❌ رد", callback_data=f"pay:admin_no:{order_id}"
                                ),
                            ]
                        ]
                    ),
                )
            except Exception as exc:
                logger.debug("admin payment notify failed: %s", exc)
    return (
        "✅ کد پیگیری ثبت شد و سفارش در صف بررسی قرار گرفت.\n"
        "اگر واریز درست باشد، معمولاً خودکار هم تأیید می‌شود؛ در غیر این صورت ادمین بررسی می‌کند.\n\n"
        f"شناسهٔ سفارش: {order_id}"
    )


async def on_admin_payments(deps: Deps, limit: int = 15) -> tuple[str, InlineKeyboardMarkup]:
    store = getattr(deps, "payments", None)
    if store is None:
        return "⚠️ سامانهٔ پرداخت آماده نیست.", InlineKeyboardMarkup([_back_buy_row()])
    orders = await store.list_recent(limit=limit)
    lines = ["💳 سفارش‌های اخیر پرداخت", ""]
    review_rows: list[list[InlineKeyboardButton]] = []
    if not orders:
        lines.append("هنوز سفارشی ثبت نشده است.")
    for order in orders:
        status = order.get("status") or "pending"
        amount = order.get("amount_toman")
        amount_text = f"{format_toman(amount)} تومان" if amount else ""
        if order.get("method") == "crypto":
            amount_text = f"{format_usdt(order.get('amount_usdt') or 0)} USDT"
        when = time.strftime("%m-%d %H:%M", time.localtime(float(order.get("created_at") or 0)))
        lines.append(
            f"• {STATUS_LABELS.get(status, status)} | {METHOD_LABELS.get(order.get('method'), order.get('method'))} | "
            f"{order.get('package')} | {amount_text} | کاربر {order.get('user_id')} | {when}\n"
            f"  سفارش: {order.get('order_id')}"
            + (f" | کد پیگیری: {order.get('track_code')}" if order.get("track_code") else "")
            + (f" | مرجع: {order.get('ref_code')}" if order.get("ref_code") else "")
        )
        if status == "awaiting_review" and len(review_rows) < 8:
            review_rows.append(
                [
                    InlineKeyboardButton(
                        f"✅ تأیید {order.get('order_id')}",
                        callback_data=f"pay:admin_ok:{order.get('order_id')}",
                    ),
                    InlineKeyboardButton(
                        "❌ رد", callback_data=f"pay:admin_no:{order.get('order_id')}"
                    ),
                ]
            )
    lines.append("\nبرای تأیید/رد دستی، دکمه‌های زیر را بزن.")
    rows = review_rows + [[InlineKeyboardButton("🔄 به‌روزرسانی", callback_data="pay:admin_list")]]
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def on_admin_payment_action(
    deps: Deps, order_id: str, admin_id: int, approve: bool, bot=None
) -> tuple[str, InlineKeyboardMarkup]:
    store = getattr(deps, "payments", None)
    if store is None:
        return "⚠️ سامانهٔ پرداخت آماده نیست.", InlineKeyboardMarkup([_back_buy_row()])
    order = await store.get(order_id)
    if order is None:
        return "⚠️ سفارش پیدا نشد.", InlineKeyboardMarkup([_back_buy_row()])
    if not approve:
        if order.get("status") == "paid":
            return (
                "⚠️ این سفارش قبلاً پرداخت شده و قابل رد نیست.",
                InlineKeyboardMarkup([[_admin_list_button()]]),
            )
        await store.set_status(order_id, "canceled")
        if bot is not None:
            try:
                await bot.send_message(
                    int(order["user_id"]),
                    "❌ پرداخت کارت‌به‌کارت شما تأیید نشد و سفارش لغو شد.\n"
                    "اگر واریزی انجام داده‌ای، کد پیگیری را با /support بفرست تا بررسی شود.",
                )
            except Exception as exc:
                logger.debug("payment reject notify failed: %s", exc)
        return (
            f"❌ سفارش {order_id} رد و لغو شد.",
            InlineKeyboardMarkup([[_admin_list_button()]]),
        )
    result = await settle_order(
        store, getattr(deps, "credits", None), order, ref_code=f"manual:{admin_id}"
    )
    if not result.get("ok"):
        message = result.get("message") or "تأیید سفارش ممکن نشد."
        return f"⚠️ {message}", InlineKeyboardMarkup([[_admin_list_button()]])
    if result.get("credited"):
        await notify_order_paid(bot, order, result)
        text = (
            f"✅ سفارش {order_id} تأیید شد و {_fa(order.get('credits', 0))} اعتبار "
            f"به کاربر {order.get('user_id')} اضافه شد."
        )
    else:
        text = f"✅ سفارش {order_id} قبلاً پرداخت/شارژ شده بود (موجودی: {_fa(result.get('balance', 0))})."
    return text, InlineKeyboardMarkup([[_admin_list_button()]])


def _admin_list_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("🔄 فهرست سفارش‌ها", callback_data="pay:admin_list")
