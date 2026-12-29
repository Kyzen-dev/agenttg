"""Alternative payment rails: card-to-card auto-verify, online gateway, USDT-TRC20."""
from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest

from agenttg.config import PaymentsSettings
from agenttg.economy import PACKAGES, CreditStore
from agenttg.payments import (
    TRC20_USDT_CONTRACT,
    OnlineGateway,
    OnlineGatewayError,
    PaymentStore,
    format_card_number,
    format_toman,
    format_usdt,
    handle_online_callback,
    parse_card_sms,
    poll_crypto,
    process_card_sms,
    verify_webhook_secret,
)
from agenttg.telegram.economy_handlers import buy_keyboard
from agenttg.telegram.payment_handlers import (
    METHOD_LABELS,
    method_available,
    on_admin_payment_action,
    on_admin_payments,
    on_pay_cancel,
    on_pay_card,
    on_pay_check,
    on_pay_crypto,
    on_pay_online,
    on_pay_track_prompt,
    on_payment_pick,
    on_pending_payment_track,
)
from agenttg.webapp.api import create_webapp
from tests.test_telegram_handlers import make_deps


class PayBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.messages.append((chat_id, text, reply_markup))
        return SimpleNamespace(message_id=len(self.messages))


async def _deps(settings, tmp_path):
    deps = make_deps(settings)
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.payments = PaymentStore(tmp_path / "payments.db")
    await deps.payments.setup()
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


# ---------------------------------------------------------------- config / amounts


def test_payments_settings_readiness():
    p = PaymentsSettings()
    assert not p.card_ready and not p.online_ready and not p.crypto_ready
    assert PaymentsSettings(card_number="6037-1111-2222-3333").card_ready
    assert PaymentsSettings(
        online_provider="zarinpal",
        online_merchant_id="m",
        online_callback_url="https://x/cb",
    ).online_ready
    assert PaymentsSettings(online_provider="  ").online_provider is None
    assert PaymentsSettings(crypto_trc20_address="TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t").crypto_ready
    assert not PaymentsSettings(crypto_trc20_address="bad-address").crypto_ready


def test_persian_number_formatting():
    assert format_toman(49_000) == "۴۹٬۰۰۰"
    assert format_usdt(1.0) == "۱.۰۰۰"
    assert format_usdt(1.25) == "۱.۲۵۰"
    assert format_card_number("6037111122223333") == "6037-1111-2222-3333"


# ---------------------------------------------------------------- store


async def test_payment_store_unique_amounts_and_status(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    one = await store.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
        ttl_minutes=30,
    )
    two = await store.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
        ttl_minutes=30,
    )
    assert 49_100 <= one["amount_toman"] <= 49_999
    assert 49_100 <= two["amount_toman"] <= 49_999
    assert one["amount_toman"] != two["amount_toman"]
    assert one["status"] == "pending"

    crypto1 = await store.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="crypto",
        amount_toman=49_000,
        amount_usdt=1.0,
    )
    crypto2 = await store.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="crypto",
        amount_toman=49_000,
        amount_usdt=1.0,
    )
    assert 1.0 < crypto1["amount_usdt"] < 1.1
    assert 1.0 < crypto2["amount_usdt"] < 1.1
    assert crypto1["usdt_units"] == round(crypto1["amount_usdt"] * 1_000_000)
    assert crypto1["amount_usdt"] != crypto2["amount_usdt"]

    assert await store.mark_paid(one["order_id"], ref_code="REF") is True
    assert await store.mark_paid(one["order_id"]) is False
    paid = await store.get(one["order_id"])
    assert paid["status"] == "paid" and paid["ref_code"] == "REF"
    assert await store.cancel_order(two["order_id"], user_id=222) is True
    assert (await store.get(two["order_id"]))["status"] == "canceled"
    # Ownership check: another user cannot cancel the order.
    third = await store.create_order(
        user_id=333,
        chat_id=333,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    assert await store.cancel_order(third["order_id"], user_id=222) is False
    await store.update_order(third["order_id"], status="pending")
    changed = await store.expire_orders(now=time.time() + 60 * 60)
    assert changed >= 1
    assert (await store.get(third["order_id"]))["status"] == "expired"

    assert await store.claim_message("card_sms", "k1", "body") is True
    assert await store.claim_message("card_sms", "k1", "body") is False


# ---------------------------------------------------------------- card SMS


def test_parse_card_sms_variants():
    parsed = parse_card_sms(
        "واریز کارت به کارت: مبلغ 49,345 تومان به کارت 6037****3333 کد پیگیری 123456"
    )
    assert parsed is not None
    assert parsed["amount_toman"] == 49_345
    assert parsed["tracking"] == "123456"
    assert parsed["card_last4"] == "3333"

    persian = parse_card_sms(
        "مبلغ ۴۹٬۳۴۵ تومان به حساب شما واریز شد. کد پیگیری: ۷۷۸۸۹۹"
    )
    assert persian is not None
    assert persian["amount_toman"] == 49_345
    assert persian["tracking"] == "778899"

    rial = parse_card_sms("مبلغ 493,450 ریال به حساب 1234567890 واریز شد")
    assert rial is not None
    assert rial["amount_toman"] == 49_345

    assert parse_card_sms("برداشت از حساب: مبلغ 49,345 تومان") is None
    assert parse_card_sms("خرید از فروشگاه: مبلغ 49,345 تومان") is None
    assert parse_card_sms("سلام، حال شما چطور است؟") is None


async def test_process_card_sms_credits_exactly_once(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    bot = PayBot()
    order = await deps.payments.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    amount = order["amount_toman"]
    sms = (
        f"واریز کارت به کارت: مبلغ {amount:,} تومان به کارت 6037****3333 "
        f"کد پیگیری 123456"
    )
    result = await process_card_sms(deps, bot, sms)
    assert result["matched"] is True
    assert result["credited"] is True
    assert result["balance"] == 5
    assert await deps.credits.balance(111) == 5
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    assert bot.messages and bot.messages[-1][0] == 111

    duplicate = await process_card_sms(deps, bot, sms)
    assert duplicate.get("duplicate") is True
    assert await deps.credits.balance(111) == 5

    # A different card is rejected before claiming the message.
    other = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    wrong = await process_card_sms(
        deps,
        bot,
        f"واریز کارت به کارت: مبلغ {other['amount_toman']:,} تومان به کارت 6037****9999",
    )
    assert wrong["reason"] == "wrong_card"
    assert await deps.credits.balance(222) == 0

    unmatched = await process_card_sms(
        deps,
        bot,
        "واریز کارت به کارت: مبلغ 77,777 تومان به کارت 6037****3333",
    )
    assert unmatched["matched"] is False


# ---------------------------------------------------------------- online gateway


async def test_zarinpal_request_and_verify(monkeypatch):
    calls = []
    responses = [
        {"data": {"code": 100, "authority": "AUTH123"}, "errors": []},
        {"data": {"code": 100, "ref_id": "REF999"}, "errors": []},
    ]

    async def fake_post(url, payload, headers=None):
        calls.append((url, payload))
        return responses.pop(0)

    monkeypatch.setattr("agenttg.payments._http_post_json", fake_post)
    gw = OnlineGateway("zarinpal", "merchant", "https://example.com/cb")
    url, authority = await gw.request(
        order_id="ord-1", amount_toman=49_000, description="خرید"
    )
    assert authority == "AUTH123"
    assert url == "https://payment.zarinpal.com/pg/StartPay/AUTH123"
    assert calls[0][1]["amount"] == 49_000
    assert calls[0][1]["currency"] == "IRT"
    assert calls[0][1]["metadata"] == {"order_id": "ord-1"}
    ok, ref, message = await gw.verify(
        order_id="ord-1", amount_toman=49_000, authority="AUTH123"
    )
    assert ok is True and ref == "REF999" and message
    assert calls[1][1]["authority"] == "AUTH123"


async def test_zibal_request_verify_and_errors(monkeypatch):
    calls = []
    responses = [
        {"result": 100, "trackId": "T555"},
        {"result": 100, "refNumber": "R555"},
    ]

    async def fake_post(url, payload, headers=None):
        calls.append((url, payload))
        return responses.pop(0)

    monkeypatch.setattr("agenttg.payments._http_post_json", fake_post)
    gw = OnlineGateway("zibal", "merchant", "https://example.com/cb")
    url, track = await gw.request(order_id="o", amount_toman=49_000, description="x")
    assert url == "https://gateway.zibal.ir/start/T555"
    assert track == "T555"
    assert calls[0][1]["amount"] == 490_000  # Rial
    ok, ref, _ = await gw.verify(order_id="o", amount_toman=49_000, authority="T555")
    assert ok is True and ref == "R555"

    async def bad_post(url, payload, headers=None):
        return {"result": 102, "message": "merchant نامعتبر"}

    monkeypatch.setattr("agenttg.payments._http_post_json", bad_post)
    with pytest.raises(OnlineGatewayError):
        await gw.request(order_id="o", amount_toman=49_000, description="x")
    ok, _, message = await gw.verify(order_id="o", amount_toman=49_000, authority="T555")
    assert ok is False and "نامعتبر" in message


async def test_online_callback_credits_idempotently(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings, "zarinpal")
    order = await deps.payments.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="online",
        amount_toman=49_000,
        provider="zarinpal",
    )
    await deps.payments.update_order(order["order_id"], authority="A1")
    verify_calls = []

    async def fake_verify(self, *, order_id, amount_toman, authority):
        verify_calls.append((order_id, amount_toman, authority))
        return True, "REF1", "پرداخت تأیید شد."

    monkeypatch.setattr(OnlineGateway, "verify", fake_verify)
    first = await handle_online_callback(deps, {"Authority": "A1", "Status": "OK"})
    assert first["ok"] is True and first["credited"] is True
    assert first["balance"] == 5
    assert await deps.credits.balance(111) == 5
    second = await handle_online_callback(deps, {"Authority": "A1", "Status": "OK"})
    assert second["ok"] is True and second.get("already") is True
    assert await deps.credits.balance(111) == 5
    assert len(verify_calls) == 1

    failed_order = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="online",
        amount_toman=49_000,
        provider="zarinpal",
    )
    await deps.payments.update_order(failed_order["order_id"], authority="A2")
    cancelled = await handle_online_callback(deps, {"Authority": "A2", "Status": "NOK"})
    assert cancelled["ok"] is False
    assert (await deps.payments.get(failed_order["order_id"]))["status"] == "failed"
    assert await deps.credits.balance(222) == 0


# ---------------------------------------------------------------- crypto


async def test_poll_crypto_matches_unique_amount(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_crypto(settings)
    bot = PayBot()
    order = await deps.payments.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="crypto",
        amount_toman=49_000,
        amount_usdt=1.0,
    )
    now_ms = int(time.time() * 1000)
    transfers = [
        {
            "tx_id": "tx-other",
            "from": "TSender1",
            "to": settings.payments.crypto_trc20_address,
            "value": 555_000,
            "token": TRC20_USDT_CONTRACT,
            "decimals": 6,
            "timestamp": now_ms,
        },
        {
            "tx_id": "tx-match",
            "from": "TSender2",
            "to": settings.payments.crypto_trc20_address,
            "value": order["usdt_units"],
            "token": TRC20_USDT_CONTRACT,
            "decimals": 6,
            "timestamp": now_ms + 1000,
        },
    ]
    seen_params = []

    async def fake_fetch(address, api_key=None, min_timestamp_ms=0, limit=50):
        seen_params.append((address, min_timestamp_ms))
        return transfers

    monkeypatch.setattr("agenttg.payments.fetch_trc20_transfers", fake_fetch)
    results = await poll_crypto(deps, bot)
    assert any(r.get("matched") for r in results)
    assert await deps.credits.balance(111) == 5
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    assert (await deps.payments.get(order["order_id"]))["tx_hash"] == "tx-match"
    assert bot.messages and bot.messages[-1][0] == 111
    assert seen_params and seen_params[0][0] == settings.payments.crypto_trc20_address

    # Same chain data again: dedupe prevents a second credit.
    await poll_crypto(deps, bot)
    assert await deps.credits.balance(111) == 5


# ---------------------------------------------------------------- webhook & routes


def test_verify_webhook_secret():
    settings = SimpleNamespace(payments=PaymentsSettings(card_webhook_secret="s3cret"))
    assert verify_webhook_secret(settings, "s3cret") is True
    assert verify_webhook_secret(settings, "wrong") is False
    empty = SimpleNamespace(payments=PaymentsSettings())
    assert verify_webhook_secret(empty, "") is False
    assert verify_webhook_secret(empty, "anything") is False


async def test_webapp_payment_routes(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    _enable_online(settings)
    settings.payments.card_webhook_secret = "s3cret"
    order = await deps.payments.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    app = create_webapp(deps)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        denied = await client.post(
            "/api/payments/card/webhook",
            json={"text": "x"},
            headers={"X-Webhook-Secret": "bad"},
        )
        assert denied.status_code == 403
        sms = (
            f"واریز کارت به کارت: مبلغ {order['amount_toman']:,} تومان "
            "به کارت 6037****3333 کد پیگیری 445566"
        )
        ok = await client.post(
            "/api/payments/card/webhook",
            json={"text": sms, "id": "m1"},
            headers={"X-Webhook-Secret": "s3cret"},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["matched"] is True and body["credited"] is True
        assert await deps.credits.balance(111) == 5

        online = await deps.payments.create_order(
            user_id=222,
            chat_id=222,
            package="starter",
            credits=5,
            method="online",
            amount_toman=49_000,
            provider="zarinpal",
        )
        await deps.payments.update_order(online["order_id"], authority="CB1")

        async def fake_verify(self, *, order_id, amount_toman, authority):
            return True, "REF-CB", "پرداخت تأیید شد."

        monkeypatch.setattr(OnlineGateway, "verify", fake_verify)
        page = await client.get(
            "/api/payments/callback", params={"Authority": "CB1", "Status": "OK"}
        )
        assert page.status_code == 200
        assert "پرداخت تأیید شد" in page.text
        assert await deps.credits.balance(222) == 5


# ---------------------------------------------------------------- Telegram UI


async def test_buy_keyboard_has_both_rails(settings):
    _ = settings
    kb = buy_keyboard()
    assert len(kb.inline_keyboard) == len(PACKAGES) + 1
    for row, key in zip(kb.inline_keyboard[: len(PACKAGES)], PACKAGES, strict=True):
        assert row[0].callback_data == f"buy:{key}"
        assert row[1].callback_data == f"pay:pick:{key}"


async def test_method_picker_and_disabled_guidance(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    text, markup = await on_payment_pick(deps, "starter")
    assert "فعال نشده" in text
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "pay:off:card" in cbs
    assert "pay:off:online" in cbs
    assert "pay:off:crypto" in cbs
    assert "buy:starter" in cbs
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert any("غیرفعال" in label for label in labels)

    card_text, card_markup = await on_pay_card(deps, 111, 111, "starter")
    assert "PAY_CARD_NUMBER" in card_text
    online_text, _ = await on_pay_online(deps, 111, 111, "starter")
    assert "PAY_ONLINE_PROVIDER" in online_text
    crypto_text, _ = await on_pay_crypto(deps, 111, 111, "starter")
    assert "PAY_TRON_ADDRESS" in crypto_text

    _enable_card(settings)
    _enable_online(settings)
    _enable_crypto(settings)
    assert all(method_available(settings, m) for m in ("card", "online", "crypto"))
    picked, picked_kb = await on_payment_pick(deps, "starter")
    assert "کارت‌به‌کارت" in picked and "USDT-TRC20" in picked
    assert METHOD_LABELS["card"] in [b.text for row in picked_kb.inline_keyboard for b in row]
    cbs = [b.callback_data for row in picked_kb.inline_keyboard for b in row]
    assert "pay:card:starter" in cbs
    assert "pay:online:starter" in cbs
    assert "pay:crypto:starter" in cbs


async def test_card_order_flow_track_and_admin_approval(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    bot = PayBot()
    text, markup = await on_pay_card(deps, 222, 222, "starter")
    assert "کارت‌به‌کارت" in text
    assert format_card_number(settings.payments.card_number) in text
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    track_cb = next(cb for cb in cbs if cb.startswith("pay:track:"))
    order_id = track_cb.split(":")[2]
    order = await deps.payments.get(order_id)
    assert order["status"] == "pending"
    assert order["user_id"] == 222
    assert f"{order['amount_toman']:,}".translate(
        str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    ).replace(",", "٬") in text
    assert "pay:check:" + order_id in cbs
    assert "pay:cancel:" + order_id in cbs

    prompt_text, _ = await on_pay_track_prompt(deps, 222, order_id)
    assert "کد پیگیری" in prompt_text
    assert deps.user_state[222]["awaiting_payment_track"] == order_id
    submitted = await on_pending_payment_track(deps, 222, "123456", bot)
    assert "ثبت شد" in submitted
    assert "awaiting_payment_track" not in deps.user_state[222]
    order = await deps.payments.get(order_id)
    assert order["status"] == "awaiting_review" and order["track_code"] == "123456"
    admin_msgs = [m for m in bot.messages if m[0] == 111]
    assert admin_msgs and "123456" in admin_msgs[-1][1]

    listing, listing_kb = await on_admin_payments(deps)
    assert order_id in listing
    callbacks = [b.callback_data for row in listing_kb.inline_keyboard for b in row]
    assert f"pay:admin_ok:{order_id}" in callbacks

    pending_text, _ = await on_pay_check(deps, 222, order_id)
    assert "بررسی" in pending_text

    approved, _ = await on_admin_payment_action(deps, order_id, 111, True, bot)
    assert "تأیید شد" in approved
    assert await deps.credits.balance(222) == PACKAGES["starter"]["credits"]
    assert any(m[0] == 222 and "پرداخت تأیید شد" in m[1] for m in bot.messages)
    again, _ = await on_admin_payment_action(deps, order_id, 111, True, bot)
    assert "قبلاً" in again
    assert await deps.credits.balance(222) == PACKAGES["starter"]["credits"]

    paid_text, _ = await on_pay_check(deps, 222, order_id)
    assert "تأیید شد" in paid_text
    cancel_paid, _ = await on_pay_cancel(deps, 222, order_id)
    assert "قابل لغو نیست" in cancel_paid

    rejected_order = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    rejected_text, _ = await on_admin_payment_action(
        deps, rejected_order["order_id"], 111, False, bot
    )
    assert "لغو شد" in rejected_text
    assert (await deps.payments.get(rejected_order["order_id"]))["status"] == "canceled"
    assert any(m[0] == 222 and "تأیید نشد" in m[1] for m in bot.messages)

    pending = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
    )
    canceled, _ = await on_pay_cancel(deps, 222, pending["order_id"])
    assert "لغو شد" in canceled
    assert (await deps.payments.get(pending["order_id"]))["status"] == "canceled"


async def test_online_and_crypto_order_creation(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings)
    _enable_crypto(settings)

    async def fake_request(self, *, order_id, amount_toman, description):
        return f"https://pay.example/{order_id}", "AUTH-X"

    monkeypatch.setattr(OnlineGateway, "request", fake_request)
    text, markup = await on_pay_online(deps, 222, 222, "plus")
    assert "زرین‌پال" in text
    urls = [b.url for row in markup.inline_keyboard for b in row if b.url]
    assert urls and urls[0].startswith("https://pay.example/")
    online_order = (await deps.payments.list_user_orders(222, limit=1))[0]
    assert online_order["method"] == "online"
    assert online_order["status"] == "pending"
    assert online_order["authority"] == "AUTH-X"

    crypto_text, crypto_kb = await on_pay_crypto(deps, 222, 222, "starter")
    assert settings.payments.crypto_trc20_address in crypto_text
    assert "USDT" in crypto_text
    crypto_cbs = [b.callback_data for row in crypto_kb.inline_keyboard for b in row]
    assert any(cb and cb.startswith("pay:check:") for cb in crypto_cbs)
    crypto_order = (await deps.payments.list_user_orders(222, limit=1))[0]
    assert crypto_order["method"] == "crypto"
    assert 1.0 < crypto_order["amount_usdt"] < 1.1


async def test_online_request_failure_is_recoverable(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings)

    async def broken_request(self, *, order_id, amount_toman, description):
        raise OnlineGatewayError("درگاه ناموفق بود")

    monkeypatch.setattr(OnlineGateway, "request", broken_request)
    text, markup = await on_pay_online(deps, 222, 222, "starter")
    assert "ناموفق" in text
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "pay:online:starter" in cbs
    order = (await deps.payments.list_user_orders(222, limit=1))[0]
    assert order["status"] == "failed"


async def test_callback_router_payment_actions(settings, tmp_path, monkeypatch):
    from agenttg.telegram.app import _on_callback

    deps = await _deps(settings, tmp_path)
    _enable_card(settings)

    class Query:
        def __init__(self, data):
            self.data = data
            self.answered = []
            self.edits = []

        async def answer(self, text=None, show_alert=False):
            self.answered.append((text, show_alert))

        async def edit_message_text(self, text, reply_markup=None):
            self.edits.append((text, reply_markup))

    def make_update(query, uid=222):
        return SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=uid, full_name="کاربر"),
            effective_chat=SimpleNamespace(id=uid, type="private"),
        )

    query = Query("pay:pick:starter")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=PayBot())
    await _on_callback(make_update(query), context)
    assert query.edits and "پرداخت اعتبار" in query.edits[-1][0]

    query = Query("pay:card:starter")
    await _on_callback(make_update(query), context)
    assert query.edits and "کارت‌به‌کارت" in query.edits[-1][0]
    cb_rows = [
        b.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for b in row
        if b.callback_data
    ]
    order_id = next(cb for cb in cb_rows if cb.startswith("pay:check:")).split(":")[2]

    # Non-admin cannot approve orders.
    order = await deps.payments.get(order_id)
    await deps.payments.update_order(order_id, status="awaiting_review")
    deny = Query(f"pay:admin_ok:{order_id}")
    await _on_callback(make_update(deny, uid=222), context)
    assert deny.edits and "فقط مالک" in deny.edits[-1][0]
    assert (await deps.payments.get(order_id))["status"] == "awaiting_review"

    # Owner approves from the callback button.
    approve = Query(f"pay:admin_ok:{order_id}")
    await _on_callback(make_update(approve, uid=111), context)
    assert approve.edits and "تأیید شد" in approve.edits[-1][0]
    assert await deps.credits.balance(222) == PACKAGES["starter"]["credits"]
    assert order["status"] != "paid"

    off = Query("pay:off:online")
    await _on_callback(make_update(off), context)
    assert off.edits and "PAY_ONLINE_PROVIDER" in off.edits[-1][0]
