"""Promo/gift codes in payments and Telegram purchase/admin flows."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import aiosqlite

from agenttg.economy import CreditStore
from agenttg.growth import GrowthStore
from agenttg.payments import (
    TRC20_USDT_CONTRACT,
    OnlineGateway,
    OnlineGatewayError,
    PaymentStore,
    expire_pending_orders,
    format_toman,
    format_usdt,
    handle_online_callback,
    poll_crypto,
    process_card_sms,
    settle_order,
)
from agenttg.telegram import admin_handlers
from agenttg.telegram.economy_handlers import _reason_label
from agenttg.telegram.payment_handlers import (
    methods_keyboard,
    on_admin_payment_action,
    on_pay_cancel,
    on_pay_card,
    on_pay_crypto,
    on_pay_online,
    on_payment_pick,
)
from agenttg.telegram.promo_handlers import (
    handle_promo_callback,
    handle_promo_text,
    on_pay_promo_clear,
    on_pay_promo_prompt,
    on_promo_code_input,
    promo_start_wizard,
    promos_text,
    redeem_command,
)
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from tests.test_telegram_handlers import FakeBot, make_deps


class PayBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.messages = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.messages.append((chat_id, text, reply_markup))
        return await super().send_message(chat_id, text, reply_markup=reply_markup, **kw)


async def _deps(settings, tmp_path):
    settings.db.sqlite_path = str(tmp_path / "core.db")
    deps = make_deps(settings)
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.payments = PaymentStore(tmp_path / "payments.db")
    await deps.payments.setup()
    deps.growth = GrowthStore(tmp_path / "growth.db")
    await deps.growth.setup()
    return deps


def _enable_card(settings):
    settings.payments.card_number = "6037-1111-2222-3333"
    settings.payments.card_holder = "تست"
    settings.payments.card_bank = "ملی"


def _enable_online(settings, provider="zarinpal"):
    settings.payments.online_provider = provider
    settings.payments.online_merchant_id = "merchant-1"
    settings.payments.online_callback_url = "https://example.com/api/payments/callback"


def _enable_crypto(settings):
    settings.payments.crypto_trc20_address = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


def _callbacks(markup) -> list[str]:
    return [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if getattr(b, "callback_data", None)
    ]


def _labels(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


async def _redemption_rows(deps, order_id=None) -> list[dict]:
    async with aiosqlite.connect(str(deps.growth._db)) as db:
        db.row_factory = aiosqlite.Row
        if order_id:
            async with db.execute(
                "SELECT * FROM code_redemptions WHERE order_id=?", (order_id,)
            ) as cur:
                rows = await cur.fetchall()
        else:
            async with db.execute("SELECT * FROM code_redemptions") as cur:
                rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def _apply_code(deps, uid, package, code):
    deps.user_state.setdefault(uid, {}).setdefault("promo_codes", {})[package] = code


def test_gift_reason_label():
    assert _reason_label("gift:GIFT3:222") == "کد هدیه"
    assert _reason_label("order:ord-1") == "خرید اعتبار (پرداخت جایگزین)"


async def test_methods_keyboard_and_picker_promo_buttons(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    _enable_online(settings)
    _enable_crypto(settings)

    plain = methods_keyboard("starter", settings)
    assert "pay:promo:starter" not in _callbacks(plain)

    text, markup = await on_payment_pick(deps, "starter", uid=222)
    assert "pay:promo:starter" in _callbacks(markup)
    assert "pay:promo_clear:starter" not in _callbacks(markup)
    assert any("کد تخفیف" in label for label in _labels(markup))

    # Without uid the picker keeps the old behavior (no promo UI).
    _text, no_uid_markup = await on_payment_pick(deps, "starter")
    assert "pay:promo:starter" not in _callbacks(no_uid_markup)

    ok, _ = await deps.growth.create_code(
        "OFF10", kind="discount", value=10, discount_type="percent"
    )
    assert ok
    await _apply_code(deps, 222, "starter", "OFF10")
    text, markup = await on_payment_pick(deps, "starter", uid=222)
    assert "pay:promo_clear:starter" in _callbacks(markup)
    assert "OFF10" in text
    assert format_toman(44_100) in text
    assert format_usdt(0.9) in text

    # Without GrowthStore the discount UI is hidden.
    deps.growth = None
    _text, no_growth_markup = await on_payment_pick(deps, "starter", uid=222)
    assert "pay:promo:starter" not in _callbacks(no_growth_markup)


async def test_pay_promo_prompt_and_code_input(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    ok, _ = await deps.growth.create_code(
        "OFF10", kind="discount", value=10, discount_type="percent"
    )
    assert ok
    await deps.growth.create_code("GIFT3", kind="gift", value=3)

    prompt, markup = await on_pay_promo_prompt(deps, 222, "starter")
    assert "کد تخفیف" in prompt
    assert deps.user_state[222]["awaiting_promo_code"] == "starter"
    assert "pay:pick:starter" in _callbacks(markup)

    text, markup = await on_promo_code_input(deps, 222, " off10 ")
    assert "awaiting_promo_code" not in deps.user_state[222]
    assert deps.user_state[222]["promo_codes"]["starter"] == "OFF10"
    assert "OFF10" in text
    assert format_toman(44_100) in text
    assert "pay:promo_clear:starter" in _callbacks(markup)

    text, markup = await on_pay_promo_clear(deps, 222, "starter")
    assert "starter" not in deps.user_state[222].get("promo_codes", {})
    assert "pay:promo:starter" in _callbacks(markup)

    deps.user_state[222]["awaiting_promo_code"] = "starter"
    bad, bad_markup = await on_promo_code_input(deps, 222, "NOPE123")
    assert "پیدا نشد" in bad
    assert "starter" not in deps.user_state[222].get("promo_codes", {})
    assert "pay:promo:starter" in _callbacks(bad_markup)

    deps.user_state[222]["awaiting_promo_code"] = "starter"
    gift, _ = await on_promo_code_input(deps, 222, "GIFT3")
    assert "کد تخفیف نیست" in gift
    assert "starter" not in deps.user_state[222].get("promo_codes", {})

    # Already used codes cannot be applied again.
    assert await deps.growth.reserve_discount("OFF10", 222, "ord-used", time.time() + 600)
    assert await deps.growth.confirm_redemption("OFF10", 222, "ord-used")
    deps.user_state[222]["awaiting_promo_code"] = "starter"
    again, _ = await on_promo_code_input(deps, 222, "OFF10")
    assert "قبلاً" in again

    # Missing GrowthStore degrades gracefully.
    deps.growth = None
    off_text, _ = await on_pay_promo_prompt(deps, 222, "starter")
    assert "فعال نیست" in off_text
    off_input, _ = await on_promo_code_input(deps, 222, "OFF10")
    assert "فعال نیست" in off_input


async def test_discount_applied_across_card_online_and_crypto(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    _enable_online(settings)
    _enable_crypto(settings)
    bot = PayBot()
    for code in ("OFF10", "OFF20", "OFF30"):
        ok, _ = await deps.growth.create_code(
            code, kind="discount", value=10, discount_type="percent"
        )
        assert ok

    # --- Card-to-card: discounted base + unique amount, confirmed by SMS ---
    await _apply_code(deps, 222, "starter", "OFF10")
    text, _markup = await on_pay_card(deps, 222, 222, "starter")
    order = (await deps.payments.list_user_orders(222, 1))[0]
    meta = json.loads(order["meta"])
    assert meta["promo_code"] == "OFF10"
    assert meta["base_toman"] == 49_000
    assert meta["discounted_toman"] == 44_100
    assert meta["discount_toman"] == 4_900
    assert 44_200 <= int(order["amount_toman"]) <= 44_199 + 1000
    assert "OFF10" in text
    assert format_toman(order["amount_toman"]) in text
    assert "starter" not in deps.user_state[222].get("promo_codes", {})
    reserved = await _redemption_rows(deps, order["order_id"])
    assert len(reserved) == 1 and reserved[0]["status"] == "reserved"

    sms = (
        f"واریز کارت به کارت: مبلغ {order['amount_toman']:,} تومان به کارت 6037****3333 "
        "کد پیگیری 123456"
    )
    settled = await process_card_sms(deps, bot, sms)
    assert settled["matched"] and settled["credited"]
    rows = await _redemption_rows(deps, order["order_id"])
    assert rows[0]["status"] == "used"
    assert (await deps.growth.get_code("OFF10"))["used_count"] == 1

    # --- Online gateway: discounted request amount, confirmed on verify ---
    await _apply_code(deps, 333, "plus", "OFF20")
    seen_amounts = []

    async def fake_request(self, *, order_id, amount_toman, description):
        seen_amounts.append(amount_toman)
        return f"https://pay.example/{order_id}", f"AUTH-{order_id[-4:]}"

    monkeypatch.setattr(OnlineGateway, "request", fake_request)
    online_text, _markup = await on_pay_online(deps, 333, 333, "plus")
    online_order = (await deps.payments.list_user_orders(333, 1))[0]
    assert seen_amounts == [134_100]
    assert int(online_order["amount_toman"]) == 134_100
    assert json.loads(online_order["meta"])["promo_code"] == "OFF20"
    assert "OFF20" in online_text
    assert "plus" not in deps.user_state[333].get("promo_codes", {})

    async def fake_verify(self, *, order_id, amount_toman, authority):
        return True, "REF-ONLINE", "پرداخت تأیید شد."

    monkeypatch.setattr(OnlineGateway, "verify", fake_verify)
    result = await handle_online_callback(
        deps, {"Authority": online_order["authority"], "Status": "OK"}
    )
    assert result["ok"] and result["credited"]
    rows = await _redemption_rows(deps, online_order["order_id"])
    assert rows[0]["status"] == "used"
    assert (await deps.growth.get_code("OFF20"))["used_count"] == 1

    # --- USDT: discounted USDT amount, confirmed by TronGrid poll ---
    await _apply_code(deps, 444, "starter", "OFF30")
    crypto_text, _markup = await on_pay_crypto(deps, 444, 444, "starter")
    crypto_order = (await deps.payments.list_user_orders(444, 1))[0]
    crypto_meta = json.loads(crypto_order["meta"])
    assert crypto_meta["promo_code"] == "OFF30"
    assert crypto_meta["base_usdt"] == 1.0
    assert crypto_meta["discounted_usdt"] == 0.9
    assert 0.9 < float(crypto_order["amount_usdt"]) < 1.0
    assert "OFF30" in crypto_text

    now_ms = int(time.time() * 1000)
    transfers = [
        {
            "tx_id": "tx-promo",
            "from": "TSender",
            "to": settings.payments.crypto_trc20_address,
            "value": crypto_order["usdt_units"],
            "token": TRC20_USDT_CONTRACT,
            "decimals": 6,
            "timestamp": now_ms,
        }
    ]

    async def fake_fetch(address, api_key=None, min_timestamp_ms=0, limit=50):
        return transfers

    monkeypatch.setattr("agenttg.payments.fetch_trc20_transfers", fake_fetch)
    results = await poll_crypto(deps, bot)
    assert any(r.get("matched") for r in results)
    rows = await _redemption_rows(deps, crypto_order["order_id"])
    assert rows[0]["status"] == "used"
    assert (await deps.growth.get_code("OFF30"))["used_count"] == 1


async def test_fixed_discount_and_invalid_code_clears_state(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings)
    ok, _ = await deps.growth.create_code("FIX20", kind="discount", value=20_000, discount_type="fixed")
    assert ok

    async def fake_request(self, *, order_id, amount_toman, description):
        return f"https://pay.example/{order_id}", f"AUTH-{order_id[-4:]}"

    monkeypatch.setattr(OnlineGateway, "request", fake_request)
    await _apply_code(deps, 222, "starter", "FIX20")
    await on_pay_online(deps, 222, 222, "starter")
    order = (await deps.payments.list_user_orders(222, 1))[0]
    assert int(order["amount_toman"]) == 29_000
    assert json.loads(order["meta"])["discount_toman"] == 20_000

    # Stored code that is no longer valid must block order creation and clear itself.
    await _apply_code(deps, 222, "starter", "GONE999")
    text, markup = await on_pay_online(deps, 222, 222, "starter")
    assert "پیدا نشد" in text
    assert "starter" not in deps.user_state[222].get("promo_codes", {})
    assert len(await deps.payments.list_user_orders(222, 10)) == 1


async def test_reserve_failure_cancels_order(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings)
    await deps.growth.create_code("OFF10", kind="discount", value=10, discount_type="percent")

    async def blocked_reserve(code, user_id, order_id, expires_at, now=None):
        return False, "سقف استفاده از این کد پر شده است."

    monkeypatch.setattr(deps.growth, "reserve_discount", blocked_reserve)

    async def fake_request(self, *, order_id, amount_toman, description):
        raise AssertionError("gateway must not be called when reservation fails")

    monkeypatch.setattr(OnlineGateway, "request", fake_request)
    await _apply_code(deps, 222, "starter", "OFF10")
    text, _markup = await on_pay_online(deps, 222, 222, "starter")
    assert "سقف" in text
    order = (await deps.payments.list_user_orders(222, 1))[0]
    assert order["status"] == "canceled"
    assert "starter" not in deps.user_state[222].get("promo_codes", {})


async def test_release_on_cancel_reject_gateway_error_callback_expiry(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    _enable_online(settings)
    bot = PayBot()
    codes = ("OFF10", "OFF11", "OFF12", "OFF13", "OFF14")
    for code in codes:
        ok, _ = await deps.growth.create_code(
            code, kind="discount", value=10, discount_type="percent"
        )
        assert ok

    # User cancel releases the reservation.
    await _apply_code(deps, 222, "starter", "OFF10")
    await on_pay_card(deps, 222, 222, "starter")
    order = (await deps.payments.list_user_orders(222, 1))[0]
    assert len(await _redemption_rows(deps, order["order_id"])) == 1
    canceled, _ = await on_pay_cancel(deps, 222, order["order_id"])
    assert "لغو شد" in canceled
    assert await _redemption_rows(deps, order["order_id"]) == []

    # Admin reject releases the reservation.
    await _apply_code(deps, 223, "starter", "OFF11")
    await on_pay_card(deps, 223, 223, "starter")
    order = (await deps.payments.list_user_orders(223, 1))[0]
    rejected, _ = await on_admin_payment_action(deps, order["order_id"], 111, False, bot)
    assert "لغو شد" in rejected
    assert await _redemption_rows(deps, order["order_id"]) == []

    # Online request failure releases the reservation.
    async def broken_request(self, *, order_id, amount_toman, description):
        raise OnlineGatewayError("درگاه ناموفق بود")

    monkeypatch.setattr(OnlineGateway, "request", broken_request)
    await _apply_code(deps, 224, "starter", "OFF12")
    failed_text, _ = await on_pay_online(deps, 224, 224, "starter")
    assert "ناموفق" in failed_text
    order = (await deps.payments.list_user_orders(224, 1))[0]
    assert order["status"] == "failed"
    assert await _redemption_rows(deps, order["order_id"]) == []

    # Online callback failure releases the reservation.
    async def fake_request(self, *, order_id, amount_toman, description):
        return f"https://pay.example/{order_id}", f"AUTH-{order_id[-4:]}"

    monkeypatch.setattr(OnlineGateway, "request", fake_request)
    await _apply_code(deps, 225, "plus", "OFF13")
    await on_pay_online(deps, 225, 225, "plus")
    order = (await deps.payments.list_user_orders(225, 1))[0]
    callback_result = await handle_online_callback(
        deps, {"Authority": order["authority"], "Status": "NOK"}
    )
    assert callback_result["ok"] is False
    assert await _redemption_rows(deps, order["order_id"]) == []

    # Expiry releases reservations and marks the order expired.
    await _apply_code(deps, 226, "starter", "OFF14")
    await on_pay_card(deps, 226, 226, "starter")
    order = (await deps.payments.list_user_orders(226, 1))[0]
    async with aiosqlite.connect(str(deps.payments._db)) as db:
        await db.execute(
            "UPDATE orders SET expires_at=? WHERE order_id=?",
            (time.time() - 60, order["order_id"]),
        )
        await db.commit()
    async with aiosqlite.connect(str(deps.growth._db)) as db:
        await db.execute(
            "UPDATE code_redemptions SET expires_at=? WHERE order_id=?",
            (time.time() - 60, order["order_id"]),
        )
        await db.commit()
    count = await expire_pending_orders(deps)
    assert count == 1
    assert (await deps.payments.get(order["order_id"]))["status"] == "expired"
    assert await _redemption_rows(deps, order["order_id"]) == []


async def test_settle_order_confirms_promo_idempotently(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    await deps.growth.create_code("OFF10", kind="discount", value=10, discount_type="percent")
    order = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="online",
        amount_toman=44_100,
        meta={"promo_code": "OFF10", "base_toman": 49_000},
    )
    ok, _ = await deps.growth.reserve_discount(
        "OFF10", 222, order["order_id"], order["expires_at"]
    )
    assert ok
    first = await settle_order(
        deps.payments, deps.credits, order, ref_code="R1", growth=deps.growth
    )
    assert first["ok"] and first["credited"]
    again = await settle_order(
        deps.payments, deps.credits, order, ref_code="R1", growth=deps.growth
    )
    assert again["ok"] and again["already"] and not again["credited"]
    assert (await deps.growth.get_code("OFF10"))["used_count"] == 1
    rows = await _redemption_rows(deps, order["order_id"])
    assert rows[0]["status"] == "used"
    assert await deps.credits.balance(222) == 5


async def test_promo_admin_wizard_create_toggle_and_audit(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    bot = FakeBot()

    text, markup = await promos_text(deps)
    assert "هنوز کدی" in text
    cbs = _callbacks(markup)
    assert "admin:promo:new:gift" in cbs
    assert "admin:promo:new:discount" in cbs

    # Gift wizard: code -> credits -> limits -> preview -> confirm
    prompt, _ = await promo_start_wizard(deps, 111, "gift")
    assert "کد" in prompt
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "code"

    bad, _ = await handle_promo_text(deps, 111, 111, "bad code")
    assert "۳ تا ۲۴" in bad
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "code"

    nxt, _ = await handle_promo_text(deps, 111, 111, "gift5")
    assert "تعداد اعتبار" in nxt
    assert deps.user_state[111]["admin_promo_draft"]["code"] == "GIFT5"
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "value"

    bad_value, _ = await handle_promo_text(deps, 111, 111, "0")
    assert "۱ تا ۱۰۰۰" in bad_value
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "value"

    limits_prompt, _ = await handle_promo_text(deps, 111, 111, "5")
    assert "سقف" in limits_prompt and "مدت" in limits_prompt
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "limits"

    preview, preview_markup = await handle_promo_text(deps, 111, 111, "10 7")
    assert "GIFT5" in preview
    assert "admin:promo:confirm" in _callbacks(preview_markup)
    assert "admin:promo:cancel" in _callbacks(preview_markup)
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "confirm"

    done, done_markup = await handle_promo_callback(deps, 111, "confirm", "")
    assert "GIFT5" in done
    assert "admin_promo_draft" not in deps.user_state[111]
    assert "admin:promos" in _callbacks(done_markup)
    gift = await deps.growth.get_code("GIFT5")
    assert gift["kind"] == "gift" and gift["value"] == 5
    assert gift["max_uses"] == 10 and gift["expires_at"] is not None

    audit = AuditLog(actions_db_path(deps.settings))
    await audit.setup()
    actions = [r["action"] for r in await audit.recent(20)]
    assert "promo_create" in actions

    # Percent discount wizard
    await promo_start_wizard(deps, 111, "discount")
    await handle_promo_text(deps, 111, 111, "OFF10")
    value_prompt, _ = await handle_promo_text(deps, 111, 111, "10%")
    assert "سقف" in value_prompt
    draft = deps.user_state[111]["admin_promo_draft"]
    assert draft["value"] == 10 and draft["discount_type"] == "percent"
    await handle_promo_text(deps, 111, 111, "0 0")
    await handle_promo_callback(deps, 111, "confirm", "")
    code = await deps.growth.get_code("OFF10")
    assert code["kind"] == "discount" and code["value"] == 10
    assert code["discount_type"] == "percent" and code["max_uses"] == 0
    assert code["expires_at"] is None

    # Fixed discount validation + cancel
    await promo_start_wizard(deps, 111, "discount")
    await handle_promo_text(deps, 111, 111, "FIX20")
    bad_pct, _ = await handle_promo_text(deps, 111, 111, "95%")
    assert "۱ تا ۹۰" in bad_pct
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "value"
    fixed_prompt, _ = await handle_promo_text(deps, 111, 111, "20000")
    assert "سقف" in fixed_prompt
    draft = deps.user_state[111]["admin_promo_draft"]
    assert draft["discount_type"] == "fixed" and draft["value"] == 20_000
    await handle_promo_text(deps, 111, 111, "0 0")
    canceled, canceled_markup = await handle_promo_callback(deps, 111, "cancel", "")
    assert "admin_promo_draft" not in deps.user_state[111]
    assert await deps.growth.get_code("FIX20") is None
    assert "admin:promo:new:discount" in _callbacks(canceled_markup)

    # Duplicate code is rejected at the code step.
    await promo_start_wizard(deps, 111, "gift")
    dup, _ = await handle_promo_text(deps, 111, 111, "GIFT5")
    assert "قبلاً" in dup
    assert deps.user_state[111]["admin_promo_draft"]["step"] == "code"
    await handle_promo_callback(deps, 111, "cancel", "")

    # Toggle active on/off and audit.
    toggle_text, _ = await handle_promo_callback(deps, 111, "toggle", "GIFT5")
    assert "GIFT5" in toggle_text
    assert (await deps.growth.get_code("GIFT5"))["active"] == 0
    await handle_promo_callback(deps, 111, "toggle", "GIFT5")
    assert (await deps.growth.get_code("GIFT5"))["active"] == 1
    actions = [r["action"] for r in await audit.recent(20)]
    assert "promo_toggle" in actions

    # Sensitive promo callbacks reject non-admins on the server side.
    denied, denied_markup = await handle_promo_callback(deps, 222, "new", "gift")
    assert "⛔ این عملیات فقط برای مالک ربات است." in denied
    assert "admin_promo_draft" not in deps.user_state.get(222, {})
    assert "admin:panel" in _callbacks(denied_markup)

    # Text routing through handle_admin_text works with the draft state.
    deps.user_state[111]["admin_promo_draft"] = {
        "kind": "gift",
        "step": "code",
        "max_uses": 0,
        "expires_days": 0,
    }
    routed = await admin_handlers.handle_admin_text(deps, bot, 111, 111, "GIFT9")
    assert isinstance(routed, tuple)
    assert "تعداد اعتبار" in routed[0]


async def test_redeem_command_gift_discount_and_errors(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    user = SimpleNamespace(id=222, username="ali", full_name="علی")

    usage = await redeem_command(deps, user, "")
    assert "کد" in usage
    empty = await redeem_command(deps, user, "   ")
    assert "کد" in empty

    await deps.growth.create_code("GIFT3", kind="gift", value=3)
    await deps.growth.create_code("OFF10", kind="discount", value=10, discount_type="percent")

    first = await redeem_command(deps, user, "gift3")
    assert "۳" in first and "اضافه شد" in first
    assert await deps.credits.balance(222) == 3
    second = await redeem_command(deps, user, "GIFT3")
    assert "قبلاً" in second
    assert await deps.credits.balance(222) == 3

    discount = await redeem_command(deps, user, "OFF10")
    assert "کد تخفیف" in discount and "/buy" in discount

    missing = await redeem_command(deps, user, "UNKNOWN")
    assert "پیدا نشد" in missing

    deps.growth = None
    off = await redeem_command(deps, user, "GIFT3")
    assert "فعال نیست" in off


async def test_staff_pay_readonly_and_admin_audit(settings, tmp_path):
    from agenttg.telegram.app import _on_callback

    deps = await _deps(settings, tmp_path)
    settings.bot.support_ids = [333]
    _enable_card(settings)
    order = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    await deps.payments.update_order(order["order_id"], status="awaiting_review", track_code="123456")

    class Query:
        def __init__(self, data):
            self.data = data
            self.edits = []

        async def answer(self, text=None, show_alert=False):
            return None

        async def edit_message_text(self, text, reply_markup=None):
            self.edits.append((text, reply_markup))

    def make_update(query, uid):
        return SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=uid, full_name="کاربر"),
            effective_chat=SimpleNamespace(id=uid, type="private"),
        )

    context = SimpleNamespace(bot_data={"deps": deps}, bot=PayBot())

    # Support can view the order list but gets no approve/reject buttons.
    listing = Query("pay:admin_list")
    await _on_callback(make_update(listing, 333), context)
    assert listing.edits and order["order_id"] in listing.edits[-1][0]
    assert "pay:admin_ok:" not in _callbacks(listing.edits[-1][1])
    assert "pay:admin_no:" not in _callbacks(listing.edits[-1][1])
    assert "فقط" in listing.edits[-1][0]

    # Sensitive payment action is rejected for support with the exact owner-only message.
    denied = Query(f"pay:admin_ok:{order['order_id']}")
    await _on_callback(make_update(denied, 333), context)
    assert denied.edits and "⛔ این عملیات فقط برای مالک ربات است." in denied.edits[-1][0]
    assert (await deps.payments.get(order["order_id"]))["status"] == "awaiting_review"

    # Regular non-staff user keeps the old denial wording.
    regular = Query(f"pay:admin_ok:{order['order_id']}")
    await _on_callback(make_update(regular, 222), context)
    assert regular.edits and "فقط مالک" in regular.edits[-1][0]

    # Admin sees action buttons and approval is audited.
    admin_list = Query("pay:admin_list")
    await _on_callback(make_update(admin_list, 111), context)
    assert f"pay:admin_ok:{order['order_id']}" in _callbacks(admin_list.edits[-1][1])

    approve = Query(f"pay:admin_ok:{order['order_id']}")
    await _on_callback(make_update(approve, 111), context)
    assert "تأیید شد" in approve.edits[-1][0]
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    audit = AuditLog(actions_db_path(deps.settings))
    await audit.setup()
    rows = await audit.recent(10)
    assert any(r["action"] == "pay_approve" and r["target"] == order["order_id"] for r in rows)
