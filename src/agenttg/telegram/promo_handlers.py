"""کدهای هدیه/تخفیف: ویزارد مدیریت، ورودی کد تخفیف در خرید، و /redeem."""
from __future__ import annotations

import logging
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.economy import PACKAGES
from agenttg.growth import CODE_RE, normalize_code
from agenttg.payments import format_toman
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import back_row
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)

_ASCII_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CANCEL_TOKENS = frozenset({"لغو", "انصراف", "cancel", "/cancel"})
DENIED_OWNER_TEXT = "⛔ این عملیات فقط برای مالک ربات است."


def _fa(value) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _to_ascii(text: str) -> str:
    return (text or "").translate(_ASCII_DIGITS)


def _parse_int(text: str) -> int | None:
    cleaned = _to_ascii(text).replace("٬", "").replace(",", "").replace("،", "").strip()
    if not re.fullmatch(r"[+-]?\d+", cleaned):
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _panel_back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


def _denied() -> tuple[str, InlineKeyboardMarkup]:
    return DENIED_OWNER_TEXT, _panel_back_markup()


async def _audit(
    deps: Deps, admin_id: int, action: str, target: str, params: str = ""
) -> None:
    try:
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        await audit.record(admin_id, action, str(target), "done", params=params)
    except Exception as exc:
        logger.debug("promo audit record failed: %s", exc)


def _wizard_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("❌ لغو", callback_data="admin:promo:cancel")],
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


def _preview_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ ساخت کد", callback_data="admin:promo:confirm"),
                InlineKeyboardButton("❌ لغو", callback_data="admin:promo:cancel"),
            ],
            [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")],
            back_row(),
        ]
    )


def _limits_prompt() -> str:
    return (
        "📏 محدودیت‌های کد را بفرست:\n"
        "• سقف استفاده (۰ = نامحدود)\n"
        "• مدت اعتبار به روز (۰ = بدون انقضا)\n\n"
        "با یک فاصله بنویس؛ مثلاً: 100 30"
    )


async def promos_text(deps: Deps) -> tuple[str, InlineKeyboardMarkup]:
    """فهرست کدهای هدیه/تخفیف + دکمه‌های ساخت و تغییر وضعیت."""
    growth = getattr(deps, "growth", None)
    if growth is None:
        return (
            "🏷 کدهای هدیه و تخفیف در این نصب فعال نیست.",
            _panel_back_markup(),
        )
    codes = await growth.list_codes(20)
    lines = ["🏷 کدهای هدیه و تخفیف", ""]
    toggle_rows: list[list[InlineKeyboardButton]] = []
    if not codes:
        lines.append("هنوز کدی ساخته نشده است.")
    now = time.time()
    for row in codes:
        code = row["code"]
        kind = row.get("kind")
        value = int(row.get("value") or 0)
        if kind == "gift":
            value_label = f"{_fa(value)} اعتبار"
            kind_label = "🎁 هدیه"
        else:
            if row.get("discount_type") == "percent":
                value_label = f"{_fa(value)}٪"
            else:
                value_label = f"{format_toman(value)} تومان"
            kind_label = "🏷 تخفیف"
        active = bool(row.get("active"))
        expires_at = row.get("expires_at")
        if expires_at is not None and float(expires_at) <= now:
            status = "منقضی"
        elif active:
            status = "فعال"
        else:
            status = "غیرفعال"
        max_uses = int(row.get("max_uses") or 0)
        used = int(row.get("used_count") or 0)
        usage = f"{_fa(used)}" + (f"/{_fa(max_uses)}" if max_uses > 0 else "/نامحدود")
        expiry = (
            time.strftime("%Y-%m-%d", time.localtime(float(expires_at)))
            if expires_at is not None
            else "بدون انقضا"
        )
        lines.append(
            f"• {code} — {kind_label} — {value_label} — استفاده: {usage} — {status} — {expiry}"
        )
        if len(toggle_rows) < 10:
            toggle_label = f"⏸ غیرفعال‌کردن {code}" if active else f"▶️ فعال‌کردن {code}"
            toggle_rows.append(
                [
                    InlineKeyboardButton(
                        toggle_label, callback_data=f"admin:promo:toggle:{code}"
                    )
                ]
            )
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("🎁 کد هدیه جدید", callback_data="admin:promo:new:gift"),
            InlineKeyboardButton("🏷 کد تخفیف جدید", callback_data="admin:promo:new:discount"),
        ]
    ]
    rows.extend(toggle_rows)
    rows.append(
        [InlineKeyboardButton("🔄 به‌روزرسانی", callback_data="admin:promos")]
    )
    rows.append(
        [InlineKeyboardButton("🛡 پنل مدیریت", callback_data="admin:panel")]
    )
    rows.append(back_row())
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def promo_start_wizard(
    deps: Deps, admin_id: int, kind: str
) -> tuple[str, InlineKeyboardMarkup]:
    """شروع ویزارد ساخت کد هدیه یا تخفیف."""
    if not is_admin(deps.settings, admin_id):
        return _denied()
    growth = getattr(deps, "growth", None)
    if growth is None:
        return "⚠️ سامانهٔ کد هدیه/تخفیف در این نصب فعال نیست.", _panel_back_markup()
    kind = (kind or "").strip().lower()
    if kind not in ("gift", "discount"):
        return "⚠️ نوع کد نامعتبر است.", _panel_back_markup()
    state = deps.user_state.setdefault(admin_id, {})
    state["admin_promo_draft"] = {
        "kind": kind,
        "step": "code",
        "max_uses": 0,
        "expires_days": 0,
    }
    if kind == "gift":
        text = (
            "🎁 ساخت کد هدیه\n\n"
            "قدم ۱ از ۴ — کد را بفرست (۳ تا ۲۴ کاراکتر انگلیسی، عدد، خط تیره یا زیرخط).\n"
            "مثلاً: GIFT5"
        )
    else:
        text = (
            "🏷 ساخت کد تخفیف\n\n"
            "قدم ۱ از ۴ — کد را بفرست (۳ تا ۲۴ کاراکتر انگلیسی، عدد، خط تیره یا زیرخط).\n"
            "مثلاً: OFF10"
        )
    return text, _wizard_markup()


def _confirm_text(draft: dict) -> str:
    code = draft.get("code", "?")
    kind = draft.get("kind")
    value = int(draft.get("value") or 0)
    if kind == "gift":
        kind_line = f"نوع: کد هدیه — {_fa(value)} اعتبار"
    elif draft.get("discount_type") == "percent":
        kind_line = f"نوع: کد تخفیف — {_fa(value)}٪"
    else:
        kind_line = f"نوع: کد تخفیف — {format_toman(value)} تومان"
    max_uses = int(draft.get("max_uses") or 0)
    expires_days = int(draft.get("expires_days") or 0)
    usage_line = f"سقف استفاده: {_fa(max_uses)}" if max_uses > 0 else "سقف استفاده: نامحدود"
    expiry_line = (
        f"مدت اعتبار: {_fa(expires_days)} روز"
        if expires_days > 0
        else "مدت اعتبار: بدون انقضا"
    )
    return (
        "👀 پیش‌نمایش کد\n\n"
        f"کد: {code}\n"
        f"{kind_line}\n"
        f"{usage_line}\n"
        f"{expiry_line}\n\n"
        "اگر درست است، «ساخت کد» را بزن؛ در غیر این صورت لغو کن."
    )


async def handle_promo_text(
    deps: Deps, admin_id: int, chat_id: int, text: str
) -> tuple[str, InlineKeyboardMarkup]:
    """پردازش متن ویزارد ساخت کد (قدم‌های code/value/limits/confirm)."""
    _ = chat_id
    if not is_admin(deps.settings, admin_id):
        return _denied()
    growth = getattr(deps, "growth", None)
    if growth is None:
        return "⚠️ سامانهٔ کد هدیه/تخفیف در این نصب فعال نیست.", _panel_back_markup()
    state = deps.user_state.setdefault(admin_id, {})
    draft = state.get("admin_promo_draft")
    if not isinstance(draft, dict):
        return await promos_text(deps)
    body = (text or "").strip()
    if body.lower() in _CANCEL_TOKENS:
        state.pop("admin_promo_draft", None)
        listing_text, listing_markup = await promos_text(deps)
        return "❎ ساخت کد لغو شد.\n\n" + listing_text, listing_markup
    step = draft.get("step")
    kind = draft.get("kind")

    if step == "code":
        clean = normalize_code(body)
        if not CODE_RE.fullmatch(clean):
            return (
                "⚠️ کد باید ۳ تا ۲۴ کاراکتر انگلیسی/عدد/خط تیره باشد.",
                _wizard_markup(),
            )
        existing = await growth.get_code(clean)
        if existing is not None:
            return "⚠️ این کد قبلاً ساخته شده است؛ کد دیگری بفرست.", _wizard_markup()
        draft["code"] = clean
        draft["step"] = "value"
        if kind == "gift":
            prompt = "🎁 تعداد اعتبار کد هدیه را بفرست (۱ تا ۱۰۰۰):"
        else:
            prompt = (
                "🏷 مقدار تخفیف را بفرست:\n"
                "• درصدی: عدد با علامت درصد، مثلاً 10%\n"
                "• مبلغ ثابت: عدد به تومان، مثلاً 20000"
            )
        return prompt, _wizard_markup()

    if step == "value":
        if kind == "gift":
            amount = _parse_int(body)
            if amount is None or not (1 <= amount <= 1000):
                return (
                    "⚠️ تعداد اعتبار کد هدیه باید بین ۱ تا ۱۰۰۰ باشد.",
                    _wizard_markup(),
                )
            draft["value"] = amount
            draft["step"] = "limits"
            return _limits_prompt(), _wizard_markup()
        raw = body.replace("٪", "%")
        is_percent = raw.endswith("%") or raw.endswith("درصد")
        if is_percent:
            number_text = raw.rstrip("%").removesuffix("درصد").strip()
            value = _parse_int(number_text)
            if value is None or not (1 <= value <= 90):
                return (
                    "⚠️ درصد تخفیف باید بین ۱ تا ۹۰ باشد.",
                    _wizard_markup(),
                )
            draft["discount_type"] = "percent"
            draft["value"] = value
        else:
            value = _parse_int(raw.replace("تومان", "").strip())
            if value is None or not (1_000 <= value <= 10_000_000):
                return (
                    "⚠️ مبلغ تخفیف باید بین ۱٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ تومان باشد.",
                    _wizard_markup(),
                )
            draft["discount_type"] = "fixed"
            draft["value"] = value
        draft["step"] = "limits"
        return _limits_prompt(), _wizard_markup()

    if step == "limits":
        parts = _to_ascii(body).replace("،", " ").split()
        if len(parts) not in (1, 2):
            return "⚠️ دو عدد با فاصله بفرست؛ مثلاً: 100 30\n\n" + _limits_prompt(), _wizard_markup()
        max_uses = _parse_int(parts[0])
        expires_days = _parse_int(parts[1]) if len(parts) == 2 else 0
        if max_uses is None or expires_days is None or max_uses < 0 or not (0 <= expires_days <= 365):
            return (
                "⚠️ سقف استفاده باید ۰ یا بیشتر و مدت اعتبار بین ۰ تا ۳۶۵ روز باشد.\n\n"
                + _limits_prompt(),
                _wizard_markup(),
            )
        draft["max_uses"] = max_uses
        draft["expires_days"] = expires_days
        draft["step"] = "confirm"
        return _confirm_text(draft), _preview_markup()

    if step == "confirm":
        return (
            "برای تأیید، دکمهٔ «ساخت کد» را بزن یا لغو کن.",
            _preview_markup(),
        )

    state.pop("admin_promo_draft", None)
    return await promos_text(deps)


async def handle_promo_callback(
    deps: Deps, admin_id: int, action: str, arg: str = ""
) -> tuple[str, InlineKeyboardMarkup]:
    """مسیریاب callback های admin:promo:* با بررسی نقش سمت سرور."""
    if not is_admin(deps.settings, admin_id):
        return _denied()
    growth = getattr(deps, "growth", None)
    if growth is None:
        return "⚠️ سامانهٔ کد هدیه/تخفیف در این نصب فعال نیست.", _panel_back_markup()
    act = (action or "").strip().lower()
    if act == "new":
        return await promo_start_wizard(deps, admin_id, arg)
    if act == "confirm":
        state = deps.user_state.get(admin_id) or {}
        draft = state.get("admin_promo_draft")
        if not isinstance(draft, dict) or draft.get("step") != "confirm":
            return (
                "⚠️ پیش‌نویس کدی برای تأیید وجود ندارد.",
                _panel_back_markup(),
            )
        ok, message = await growth.create_code(
            draft.get("code", ""),
            kind=draft.get("kind", "gift"),
            value=int(draft.get("value") or 0),
            discount_type=draft.get("discount_type"),
            max_uses=int(draft.get("max_uses") or 0),
            expires_days=int(draft.get("expires_days") or 0),
            created_by=admin_id,
        )
        if not ok:
            return f"⚠️ {message}", _preview_markup()
        code = draft.get("code", "")
        state.pop("admin_promo_draft", None)
        await _audit(
            deps,
            admin_id,
            "promo_create",
            code,
            params=f"{draft.get('kind')} value={draft.get('value')} max={draft.get('max_uses')} days={draft.get('expires_days')}",
        )
        listing_text, listing_markup = await promos_text(deps)
        return f"✅ کد {code} ساخته شد.\n\n{listing_text}", listing_markup
    if act == "cancel":
        deps.user_state.setdefault(admin_id, {}).pop("admin_promo_draft", None)
        listing_text, listing_markup = await promos_text(deps)
        return "❎ ساخت کد لغو شد.\n\n" + listing_text, listing_markup
    if act == "toggle":
        code = normalize_code(arg)
        row = await growth.get_code(code)
        if row is None:
            listing_text, listing_markup = await promos_text(deps)
            return "⚠️ کد پیدا نشد.\n\n" + listing_text, listing_markup
        new_active = not bool(row.get("active"))
        await growth.set_active(code, new_active)
        await _audit(deps, admin_id, "promo_toggle", code, params=f"active={int(new_active)}")
        listing_text, listing_markup = await promos_text(deps)
        label = "فعال" if new_active else "غیرفعال"
        return f"✅ کد {code} {label} شد.\n\n{listing_text}", listing_markup
    return await promos_text(deps)


# ---------------------------------------------------------------- user purchase flow


def _back_to_methods_markup(package_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "↩️ بازگشت به روش‌های پرداخت", callback_data=f"pay:pick:{package_key}"
                )
            ],
            [InlineKeyboardButton("🏠 بازگشت به خرید اعتبار", callback_data="nav:economy")],
        ]
    )


async def on_pay_promo_prompt(
    deps: Deps, uid: int, package_key: str
) -> tuple[str, InlineKeyboardMarkup]:
    package = PACKAGES.get(package_key)
    if package is None:
        return "⚠️ بستهٔ نامعتبر است.", InlineKeyboardMarkup([back_row()])
    growth = getattr(deps, "growth", None)
    if growth is None:
        return (
            "⚠️ کد تخفیف در این نصب فعال نیست.",
            _back_to_methods_markup(package_key),
        )
    state = deps.user_state.setdefault(uid, {})
    state["awaiting_promo_code"] = package_key
    text = (
        f"🏷 ثبت کد تخفیف — {package['title']}\n\n"
        "کد تخفیف را در یک پیام بفرست (حروف انگلیسی و عدد).\n"
        "کد روی کارت‌به‌کارت، درگاه آنلاین و USDT اعمال می‌شود و روی قیمت Telegram Stars اثری ندارد.\n\n"
        "برای انصراف /cancel یا دکمهٔ زیر را بزن."
    )
    return text, _back_to_methods_markup(package_key)


async def on_promo_code_input(
    deps: Deps, uid: int, text: str
) -> tuple[str, InlineKeyboardMarkup]:
    state = deps.user_state.setdefault(uid, {})
    package_key = state.pop("awaiting_promo_code", None)
    growth = getattr(deps, "growth", None)
    if growth is None:
        return (
            "⚠️ کد تخفیف در این نصب فعال نیست.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🏠 خرید اعتبار", callback_data="nav:economy")],
                    back_row(),
                ]
            ),
        )
    if not package_key or package_key not in PACKAGES:
        return (
            "⚠️ درخواست ثبت کد تخفیف فعالی وجود ندارد. از /buy دوباره شروع کن.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🏠 خرید اعتبار", callback_data="nav:economy")],
                    back_row(),
                ]
            ),
        )
    clean = normalize_code((text or "").split()[0] if (text or "").split() else "")
    if not clean:
        ok, payload = False, "کد تخفیف پیدا نشد."
    else:
        ok, payload = await growth.check_discount(clean, int(uid))
    from agenttg.telegram.payment_handlers import on_payment_pick

    if not ok:
        picker_text, picker_markup = await on_payment_pick(deps, package_key, uid=uid)
        return f"⚠️ {payload}\n\n{picker_text}", picker_markup
    assert isinstance(payload, dict)
    clean = str(payload.get("code") or clean).strip().upper()
    state.setdefault("promo_codes", {})[package_key] = clean
    picker_text, picker_markup = await on_payment_pick(deps, package_key, uid=uid)
    return f"✅ کد تخفیف {clean} اعمال شد.\n\n{picker_text}", picker_markup


async def on_pay_promo_clear(
    deps: Deps, uid: int, package_key: str
) -> tuple[str, InlineKeyboardMarkup]:
    state = deps.user_state.setdefault(uid, {})
    codes = state.get("promo_codes")
    if isinstance(codes, dict):
        codes.pop(package_key, None)
    from agenttg.telegram.payment_handlers import on_payment_pick

    picker_text, picker_markup = await on_payment_pick(deps, package_key, uid=uid)
    return f"✅ کد تخفیف از این خرید حذف شد.\n\n{picker_text}", picker_markup


# ---------------------------------------------------------------- /redeem


async def redeem_command(deps: Deps, user, arg: str = "") -> str:
    """ثبت کد هدیه (افزودن اعتبار) یا راهنمای کد تخفیف."""
    growth = getattr(deps, "growth", None)
    if growth is None:
        return "⚠️ ثبت کد هدیه و تخفیف در این نصب فعال نیست."
    raw = (arg or "").strip()
    if not raw:
        return (
            "🎁 ثبت کد هدیه یا تخفیف\n\n"
            "کد را بعد از دستور بفرست؛ مثلاً: /redeem GIFT5\n"
            "کد تخفیف را هنگام خرید از /buy روی «کد تخفیف» هم می‌توانی وارد کنی."
        )
    code = normalize_code(raw.split()[0])
    _ok, message = await growth.redeem_gift(
        code, int(user.id), getattr(deps, "credits", None)
    )
    return message
