"""Regression tests for the second hardening audit (decision-tree failure modes)."""
from __future__ import annotations

import asyncio
import sqlite3
import time
from types import SimpleNamespace

import aiosqlite
import pytest
from pydantic import ValidationError
from telegram.error import Forbidden, RetryAfter

from agenttg.admin_service import (
    dashboard_data,
    funnel_data,
    segment_user_ids,
)
from agenttg.backup import backup_db, run_backup
from agenttg.config import PaymentsSettings, TelegramActionsSettings, WebappSettings
from agenttg.economy import WELCOME_CREDITS, CreditStore
from agenttg.growth import GrowthStore
from agenttg.payments import (
    TRC20_USDT_CONTRACT,
    OnlineGateway,
    OnlineGatewayError,
    PaymentStore,
    fetch_trc20_transfers,
    handle_online_callback,
    poll_card_imap,
    poll_crypto,
    process_card_sms,
    settle_order,
)
from agenttg.rate_limit import RateLimiter
from agenttg.reminders import ReminderScheduler, ReminderStore
from agenttg.telegram.admin_handlers import _runtime_root, _send_segmented
from agenttg.telegram.app import (
    _cmd_forgetdoc,
    _cmd_start,
    _on_callback,
    initialize_runtime,
)
from agenttg.telegram.auth import AuthMiddleware
from agenttg.telegram.payment_handlers import (
    on_admin_payment_action,
    on_pending_payment_track,
)
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import make_deps


class _Bot:
    def __init__(self):
        self.messages: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.messages))


async def _deps(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "user_settings.db")
    await deps.settings_store.setup()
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


def _noon_now() -> float:
    from datetime import datetime

    return datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()


async def _paid_order(deps, *, uid, package, method, amount_toman, paid_at, credits=20):
    order = await deps.payments.create_order(
        user_id=uid,
        chat_id=uid,
        package=package,
        credits=credits,
        method=method,
        amount_toman=amount_toman,
    )
    await deps.payments.mark_paid(order["order_id"])
    await deps.payments.update_order(order["order_id"], paid_at=paid_at)
    return await deps.payments.get(order["order_id"])


# ---------------------------------------------------------------- economy


async def test_credit_store_per_user_dedupe_and_atomic_start(tmp_path):
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    assert await store.add_payment_once(1, 5, "order:x") == (5, True)
    assert await store.add_payment_once(2, 5, "order:x") == (5, True)
    assert await store.add_payment_once(1, 5, "order:x") == (5, False)

    balance, granted = await store.start_user(10, referrer_id=1)
    assert granted is True
    assert balance == WELCOME_CREDITS + 1
    assert await store.balance(1) == 6
    balance2, granted2 = await store.start_user(10, referrer_id=1)
    assert granted2 is False and balance2 == balance
    assert await store.balance(1) == 6

    balance3, granted3 = await store.start_user(11, referrer_id=11)
    assert granted3 is False and balance3 == WELCOME_CREDITS

    results = await asyncio.gather(store.start_user(20, 1), store.start_user(20, 1))
    assert sum(1 for _, granted_flag in results if granted_flag) == 1
    assert await store.balance(20) == WELCOME_CREDITS + 1
    assert await store.balance(1) == 7


async def test_credit_store_concurrent_payment_once(tmp_path):
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    results = await asyncio.gather(
        *[store.add_payment_once(1, 5, "order:race") for _ in range(5)]
    )
    assert sum(1 for _, credited in results if credited) == 1
    assert await store.balance(1) == 5


async def test_credit_store_legacy_duplicates_do_not_break_setup(tmp_path):
    path = tmp_path / "credits.db"
    store = CreditStore(path)
    await store.setup()
    async with aiosqlite.connect(path) as db:
        await db.execute("DROP INDEX IF EXISTS idx_ledger_unique_grant")
        await db.execute(
            "INSERT INTO ledger (user_id, delta, reason, ts) VALUES (1, 3, 'welcome', 1)"
        )
        await db.execute(
            "INSERT INTO ledger (user_id, delta, reason, ts) VALUES (1, 3, 'welcome', 2)"
        )
        await db.commit()
    await store.setup()
    assert await store.add_payment_once(1, 5, "order:dup") == (5, True)
    assert await store.add_payment_once(1, 5, "order:dup") == (5, False)


# ---------------------------------------------------------------- growth


async def test_growth_late_promo_confirmation_after_expiry_sweep(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    await store.create_code(
        "LATE10", kind="discount", value=10, discount_type="percent", max_uses=2
    )
    exp = time.time() + 60
    assert (await store.reserve_discount("LATE10", 1, "ord-late", exp))[0] is True
    assert await store.release_expired_reservations(now=exp + 1) == 1
    assert await store.confirm_redemption("LATE10", 1, "ord-late") is True
    assert (await store.get_code("LATE10"))["used_count"] == 1
    assert await store.confirm_redemption("LATE10", 1, "ord-late") is True
    assert (await store.get_code("LATE10"))["used_count"] == 1
    assert await store.confirm_redemption("LATE10", 1, "ord-unknown") is False

    # If the user already used the code on another order, late confirm stays idempotent.
    await store.create_code(
        "LATE20", kind="discount", value=20, discount_type="percent", max_uses=5
    )
    exp2 = time.time() + 60
    assert (await store.reserve_discount("LATE20", 2, "ord-a", exp2))[0] is True
    await store.release_expired_reservations(now=exp2 + 1)
    assert (
        await store.reserve_discount("LATE20", 2, "ord-b", exp2 + 100, now=exp2 + 2)
    )[0] is True
    assert await store.confirm_redemption("LATE20", 2, "ord-b") is True
    assert (await store.get_code("LATE20"))["used_count"] == 1
    assert await store.confirm_redemption("LATE20", 2, "ord-a") is True
    assert (await store.get_code("LATE20"))["used_count"] == 1

    # Expired late-confirm records are cleaned after 30 days.
    await store.create_code("OLD10", kind="discount", value=10, discount_type="percent")
    exp3 = time.time() + 60
    assert (await store.reserve_discount("OLD10", 5, "ord-old", exp3))[0] is True
    await store.release_expired_reservations(now=exp3 + 1)
    await store.release_expired_reservations(now=exp3 + 31 * 86400)
    assert await store.confirm_redemption("OLD10", 5, "ord-old") is False


async def test_growth_gift_recovery_and_reserved_cap(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    credits = CreditStore(tmp_path / "credits.db")
    await credits.setup()
    await store.create_code("GIFT5", kind="gift", value=5, max_uses=1)
    async with aiosqlite.connect(tmp_path / "growth.db") as db:
        await db.execute(
            "INSERT INTO code_redemptions (code, user_id, kind, status, credits, created_at) "
            "VALUES ('GIFT5', 1, 'gift', 'reserved', 5, ?)",
            (time.time(),),
        )
        await db.commit()
    ok, msg = await store.redeem_gift("GIFT5", 2, credits)
    assert ok is False and "سقف" in msg
    ok, _ = await store.redeem_gift("GIFT5", 1, credits)
    assert ok is True
    assert await credits.balance(1) == 5
    assert (await store.get_code("GIFT5"))["used_count"] == 1
    ok, msg = await store.redeem_gift("GIFT5", 1, credits)
    assert ok is False and "قبلاً" in msg

    # Crash after credit but before finalize: retry does not double-credit.
    await store.create_code("GIFT7", kind="gift", value=7)
    async with aiosqlite.connect(tmp_path / "growth.db") as db:
        await db.execute(
            "INSERT INTO code_redemptions (code, user_id, kind, status, credits, created_at) "
            "VALUES ('GIFT7', 3, 'gift', 'reserved', 7, ?)",
            (time.time(),),
        )
        await db.commit()
    balance, credited = await credits.add_payment_once(3, 7, "gift:GIFT7:3")
    assert credited is True and balance == 7
    ok, _ = await store.redeem_gift("GIFT7", 3, credits)
    assert ok is True
    assert await credits.balance(3) == 7
    assert (await store.get_code("GIFT7"))["used_count"] == 1


async def test_growth_gift_concurrent_redemption_credits_once(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    credits = CreditStore(tmp_path / "credits.db")
    await credits.setup()
    await store.create_code("RACE", kind="gift", value=4)
    results = await asyncio.gather(
        store.redeem_gift("RACE", 7, credits),
        store.redeem_gift("RACE", 7, credits),
    )
    assert any(ok for ok, _ in results)
    assert await credits.balance(7) == 4
    assert (await store.get_code("RACE"))["used_count"] == 1


# ---------------------------------------------------------------- payments


async def test_payment_store_concurrent_unique_amounts(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    card_orders = await asyncio.gather(
        *[
            store.create_order(
                user_id=100 + i,
                chat_id=100 + i,
                package="starter",
                credits=5,
                method="card",
                amount_toman=49_000,
            )
            for i in range(8)
        ]
    )
    amounts = [order["amount_toman"] for order in card_orders]
    assert len(set(amounts)) == len(amounts)
    crypto_orders = await asyncio.gather(
        *[
            store.create_order(
                user_id=200 + i,
                chat_id=200 + i,
                package="starter",
                credits=5,
                method="crypto",
                amount_toman=49_000,
                amount_usdt=1.0,
            )
            for i in range(8)
        ]
    )
    units = [order["usdt_units"] for order in crypto_orders]
    assert len(set(units)) == len(units)


async def test_payment_store_paid_summary_and_seen_messages(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    one = await store.create_order(
        user_id=1, chat_id=1, package="starter", credits=5, method="online", amount_toman=49_000
    )
    two = await store.create_order(
        user_id=1, chat_id=1, package="plus", credits=20, method="online", amount_toman=149_000
    )
    await store.create_order(
        user_id=1, chat_id=1, package="pro", credits=50, method="online", amount_toman=399_000
    )
    await store.mark_paid(one["order_id"])
    await store.mark_paid(two["order_id"])
    assert await store.paid_summary(1) == (2, 49_000 + 149_000)
    assert await store.paid_summary(2) == (0, 0)

    assert await store.claim_message("card_sms", "k1", "body") is True
    await store.set_message_order("card_sms", "k1", "ord-1")
    await store.release_message("card_sms", "k1")
    assert await store.claim_message("card_sms", "k1", "body") is False
    assert await store.claim_message("card_sms", "k2", "body") is True
    await store.release_message("card_sms", "k2")
    assert await store.claim_message("card_sms", "k2", "body") is True
    async with aiosqlite.connect(tmp_path / "payments.db") as db:
        await db.execute(
            "UPDATE seen_messages SET received_at=?", (time.time() - 40 * 86400,)
        )
        await db.commit()
    assert await store.prune_seen_messages() >= 1


async def test_settle_order_heals_missing_credit_and_handles_races(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    order = await deps.payments.create_order(
        user_id=111, chat_id=111, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await deps.payments.mark_paid(order["order_id"]) is True
    result = await settle_order(deps.payments, deps.credits, order)
    assert result["ok"] is True and result["already"] is True
    assert result["credited"] is True
    assert await deps.credits.balance(111) == 5
    again = await settle_order(deps.payments, deps.credits, order)
    assert again["ok"] is True and again["credited"] is False
    assert await deps.credits.balance(111) == 5

    canceled = await deps.payments.create_order(
        user_id=222, chat_id=222, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await deps.payments.cancel_order(canceled["order_id"], 222) is True
    res = await settle_order(deps.payments, deps.credits, canceled)
    assert res["ok"] is False and res["credited"] is False
    assert await deps.credits.balance(222) == 0

    race = await deps.payments.create_order(
        user_id=333, chat_id=333, package="starter", credits=5, method="online", amount_toman=49_000
    )
    results = await asyncio.gather(
        settle_order(deps.payments, deps.credits, race),
        settle_order(deps.payments, deps.credits, race),
    )
    assert all(r["ok"] for r in results)
    assert sum(1 for r in results if r["credited"]) == 1
    assert await deps.credits.balance(333) == 5


async def test_process_card_sms_releases_claim_for_retry(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    bot = _Bot()
    sms_amount = 49_345
    sms = (
        f"واریز کارت به کارت: مبلغ {sms_amount:,} تومان به کارت 6037****3333 "
        "کد پیگیری 123456"
    )
    unmatched = await process_card_sms(deps, bot, sms)
    assert unmatched["matched"] is False

    async def fixed_amount(self, base_toman, now, db=None):
        return sms_amount

    monkeypatch.setattr(PaymentStore, "_unique_card_amount", fixed_amount)
    order = await deps.payments.create_order(
        user_id=111, chat_id=111, package="starter", credits=5, method="card", amount_toman=49_000
    )
    assert order["amount_toman"] == sms_amount
    retried = await process_card_sms(deps, bot, sms)
    assert retried["matched"] is True and retried["credited"] is True
    assert await deps.credits.balance(111) == 5

    # Exception during settlement releases the claim so the next poll can retry.
    deps2 = await _deps(settings, tmp_path / "second")
    order2 = await deps2.payments.create_order(
        user_id=222, chat_id=222, package="starter", credits=5, method="card", amount_toman=49_000
    )
    sms2 = (
        f"واریز کارت به کارت: مبلغ {order2['amount_toman']:,} تومان به کارت 6037****3333 "
        "کد پیگیری 999888"
    )
    import agenttg.payments as payments_module

    real_settle = payments_module.settle_order

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(payments_module, "settle_order", boom)
    with pytest.raises(RuntimeError):
        await process_card_sms(deps2, bot, sms2)
    monkeypatch.setattr(payments_module, "settle_order", real_settle)
    retried2 = await process_card_sms(deps2, bot, sms2)
    assert retried2["matched"] is True and retried2["credited"] is True
    assert await deps2.credits.balance(222) == 5


async def test_poll_crypto_strict_matching_and_retry(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_crypto(settings)
    bot = _Bot()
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
    address = settings.payments.crypto_trc20_address
    transfers = [
        {
            "tx_id": "tx-empty-to",
            "from": "T1",
            "to": "",
            "value": order["usdt_units"],
            "token": TRC20_USDT_CONTRACT,
            "decimals": 6,
            "timestamp": now_ms,
        },
        {
            "tx_id": "tx-wrong-token",
            "from": "T1",
            "to": address,
            "value": order["usdt_units"],
            "token": "TRON",
            "decimals": 6,
            "timestamp": now_ms,
        },
    ]

    async def fake_fetch(address, api_key=None, min_timestamp_ms=0, limit=50):
        return transfers

    monkeypatch.setattr("agenttg.payments.fetch_trc20_transfers", fake_fetch)
    assert await poll_crypto(deps, bot) == []
    assert await deps.credits.balance(111) == 0

    good = {
        "tx_id": "tx-good",
        "from": "T1",
        "to": address,
        "value": order["usdt_units"],
        "token": TRC20_USDT_CONTRACT,
        "decimals": 6,
        "timestamp": now_ms + 1,
    }
    transfers[:] = [good]
    import agenttg.payments as payments_module

    real_settle = payments_module.settle_order

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(payments_module, "settle_order", boom)
    failed = await poll_crypto(deps, bot)
    assert failed and failed[0]["ok"] is False and failed[0]["reason"] == "error"
    assert await deps.credits.balance(111) == 0
    monkeypatch.setattr(payments_module, "settle_order", real_settle)
    retried = await poll_crypto(deps, bot)
    assert any(r.get("matched") for r in retried)
    assert await deps.credits.balance(111) == 5


async def test_fetch_trc20_transfers_paginates_and_parses_safely(monkeypatch):
    pages = [
        {
            "data": [
                {
                    "transaction_id": "t1",
                    "from": "A",
                    "to": "B",
                    "value": "100",
                    "token_info": {"address": TRC20_USDT_CONTRACT, "decimals": "6"},
                    "block_timestamp": 10,
                },
                {
                    "transaction_id": "t2",
                    "from": "A",
                    "to": "B",
                    "value": "bad",
                    "token_info": {},
                },
            ],
            "meta": {"fingerprint": "fp1"},
        },
        {
            "data": [
                {
                    "transaction_id": "t3",
                    "from": "A",
                    "to": "B",
                    "value": "200",
                    "token_info": {"address": TRC20_USDT_CONTRACT, "decimals": "bad"},
                    "block_timestamp": 20,
                }
            ],
            "meta": {"fingerprint": "fp2"},
        },
        {"data": [], "meta": {"fingerprint": "fp3"}},
    ]
    calls = []

    async def fake_get(url, params=None, headers=None):
        calls.append(dict(params or {}))
        return pages[len(calls) - 1]

    monkeypatch.setattr("agenttg.payments._http_get_json", fake_get)
    transfers = await fetch_trc20_transfers("TADDR", api_key="k", min_timestamp_ms=5, limit=2)
    assert [t["tx_id"] for t in transfers] == ["t1", "t3"]
    assert transfers[0]["decimals"] == 6
    assert transfers[1]["decimals"] == 6
    assert len(calls) == 3
    assert "fingerprint" not in calls[0]
    assert calls[1]["fingerprint"] == "fp1"
    assert calls[2]["fingerprint"] == "fp2"


async def test_online_callback_paid_order_ignores_failed_status(settings, tmp_path, monkeypatch):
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
    await deps.payments.update_order(order["order_id"], authority="PAID1")

    async def fake_verify(self, *, order_id, amount_toman, authority):
        return True, "REF", "ok"

    monkeypatch.setattr(OnlineGateway, "verify", fake_verify)
    first = await handle_online_callback(deps, {"Authority": "PAID1", "Status": "OK"})
    assert first["ok"] is True and first["credited"] is True
    second = await handle_online_callback(deps, {"Authority": "PAID1", "Status": "NOK"})
    assert second["ok"] is True and second.get("already") is True
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    assert await deps.credits.balance(111) == 5


# ---------------------------------------------------------------- backup / reminders / rate limit


def _make_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('ok')")
    conn.commit()
    conn.close()


def test_backup_copies_images_and_cleans_partial_on_failure(tmp_path, monkeypatch):
    data = tmp_path / "data"
    _make_db(data / "agenttg.db")
    images = data / "images"
    images.mkdir(parents=True)
    (images / "p.png").write_bytes(b"PNG")
    out = run_backup(tmp_path, data, db_names=("agenttg.db",), keep=3)
    assert out is not None and (out / "images" / "p.png").read_bytes() == b"PNG"

    import agenttg.backup as backup_module

    real = backup_module.backup_db
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("corrupt")
        return real(src, dst)

    _make_db(data / "usage.db")
    monkeypatch.setattr(backup_module, "backup_db", flaky)
    before = {p.name for p in (tmp_path / "backups").iterdir()}
    with pytest.raises(RuntimeError):
        run_backup(tmp_path, data, db_names=("agenttg.db", "usage.db"), keep=3)
    after = {p.name for p in (tmp_path / "backups").iterdir()}
    assert after == before


def test_backup_db_raises_on_corrupt_source(tmp_path):
    src = tmp_path / "bad.db"
    src.write_bytes(b"not a sqlite database" * 10)
    with pytest.raises(sqlite3.DatabaseError):
        backup_db(src, tmp_path / "out.db")


async def test_reminder_scheduler_disables_forbidden_and_keeps_retry_after(tmp_path):
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    now = time.time()
    rid_forbidden = await store.add(111, 111, "بلاک", now - 1)
    rid_retry = await store.add(222, 222, "ریت", now - 1)

    class Bot:
        def __init__(self):
            self.calls: list[int] = []

        async def send_message(self, chat_id, text, **kwargs):
            self.calls.append(chat_id)
            if chat_id == 111:
                raise Forbidden("blocked")
            if chat_id == 222 and self.calls.count(222) == 1:
                raise RetryAfter(1)

    bot = Bot()
    scheduler = ReminderScheduler(store, bot)
    assert await scheduler.tick(now) == 0
    rows = {r.id: r for r in await store.list_for_user(111)}
    assert rows[rid_forbidden].enabled is False
    rows2 = {r.id: r for r in await store.list_for_user(222)}
    assert rows2[rid_retry].enabled is True
    assert await scheduler.tick(now) == 1
    assert (await store.list_for_user(222))[0].enabled is False


def test_rate_limiter_peek_no_side_effect_and_prunes_stale():
    limiter = RateLimiter(per_minute=100, per_hour=1000)
    assert limiter.peek(1, now=100) == (True, 0)
    assert 1 not in limiter._hits
    assert limiter.check(1, now=100)[0] is True
    assert limiter.peek(1, now=101) == (True, 0)
    assert len(limiter._hits[1]) == 1
    for i in range(256):
        limiter.check(1000 + i, now=100 + 4000)
    assert 1 not in limiter._hits


# ---------------------------------------------------------------- settings / admin / callbacks


async def test_user_settings_search_digits_and_delete_user(tmp_path):
    store = UserSettingsStore(tmp_path / "settings.db")
    await store.setup()
    await store.touch_user(12345, username="ali", full_name="علی")
    await store.touch_user(67890, username="sara", full_name="سارا")
    assert [u["user_id"] for u in await store.search_users("۱۲۳۴۵")] == [12345]
    assert [u["user_id"] for u in await store.search_users("١٢٣٤٥")] == [12345]
    assert [u["user_id"] for u in await store.search_users("@ali")] == [12345]
    await store.block(999, "test")
    assert await store.delete_user(999) is True
    assert await store.is_blocked(999) is False
    assert await store.delete_user(999) is False
    await store.touch_user(777)
    assert await store.delete_user(777) is True
    assert await store.get_known_user(777) is None


async def test_admin_service_ignores_unknown_payers_and_credit_users(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    now = _noon_now()
    await deps.settings_store.touch_user(10, username="a", full_name="الف")
    await deps.settings_store.touch_user(20, username="b", full_name="ب")
    await _paid_order(
        deps, uid=10, package="plus", method="online", amount_toman=149_000, paid_at=now - 60
    )
    await _paid_order(
        deps, uid=10, package="starter", method="online", amount_toman=49_000, paid_at=now - 120
    )
    await _paid_order(
        deps, uid=999, package="plus", method="online", amount_toman=149_000, paid_at=now - 60
    )
    await _paid_order(
        deps, uid=999, package="starter", method="online", amount_toman=49_000, paid_at=now - 120
    )
    await deps.credits.ensure_welcome(20)
    await deps.credits.spend(20, 1, "image")
    await deps.credits.ensure_welcome(888)
    await deps.credits.spend(888, 1, "image")

    data = await dashboard_data(deps, now=now)
    assert data["payers"] == 1
    funnel = await funnel_data(deps, now=now)
    assert funnel["payers"] == 1
    assert funnel["credit_users"] == 1
    assert funnel["repeat_payers"] == 1
    assert set(await segment_user_ids(deps, "payers")) == {10}


def test_config_bounds_validation():
    with pytest.raises(ValidationError):
        PaymentsSettings(imap_port=0)
    with pytest.raises(ValidationError):
        PaymentsSettings(imap_poll_interval=1)
    with pytest.raises(ValidationError):
        PaymentsSettings(card_order_ttl_minutes=0)
    with pytest.raises(ValidationError):
        PaymentsSettings(crypto_poll_interval=1000)
    with pytest.raises(ValidationError):
        WebappSettings(port=70000)
    with pytest.raises(ValidationError):
        TelegramActionsSettings(rate_limit_per_minute=0)
    assert PaymentsSettings(imap_port=993, imap_poll_interval=3, card_order_ttl_minutes=1).imap_port == 993


async def test_malformed_callbacks_are_handled(settings, tmp_path):
    deps = await _deps(settings, tmp_path)

    class Query:
        def __init__(self, data):
            self.data = data
            self.edits = []

        async def answer(self, *args, **kwargs):
            pass

        async def edit_message_text(self, text, reply_markup=None, **kwargs):
            self.edits.append((text, reply_markup))

    def update(query):
        return SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=111, username="u", full_name="کاربر"),
            effective_chat=SimpleNamespace(id=111, type="private"),
        )

    query = Query("cancel_reminder:not-a-number")
    await _on_callback(update(query), SimpleNamespace(bot_data={"deps": deps}, bot=_Bot()))
    assert query.edits and "نامعتبر" in query.edits[-1][0]

    class Approvals:
        def __init__(self):
            self.calls = []

        async def resolve(self, *args):
            self.calls.append(args)
            return False

    approvals = Approvals()
    query2 = Query("approve:xyz")
    await _on_callback(
        update(query2),
        SimpleNamespace(bot_data={"deps": deps, "approvals": approvals}, bot=_Bot()),
    )
    assert approvals.calls == []
    assert query2.edits and "منقضی یا نامعتبر" in query2.edits[-1][0]


async def test_cmd_start_grants_referral_once(settings, tmp_path):
    deps = make_deps(settings)
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()

    class Message:
        def __init__(self):
            self.replies = []

        async def reply_text(self, text, reply_markup=None, **kwargs):
            self.replies.append(text)

    message = Message()
    update = SimpleNamespace(effective_user=SimpleNamespace(id=500), message=message)
    bot = _Bot()
    context = SimpleNamespace(args=["ref_111"], bot=bot, bot_data={"deps": deps})
    await _cmd_start(update, context)
    assert await deps.credits.balance(500) == WELCOME_CREDITS + 1
    assert await deps.credits.balance(111) == 1
    assert bot.messages and bot.messages[0][0] == 111
    await _cmd_start(update, context)
    assert await deps.credits.balance(500) == WELCOME_CREDITS + 1
    assert await deps.credits.balance(111) == 1


async def test_auth_middleware_touch_signature_and_prune():
    calls = []

    async def legacy(uid):
        calls.append(("legacy", uid))

    mw = AuthMiddleware(settings=None, user_touch=legacy)
    await mw._touch(1, username="u", full_name="n")
    assert calls == [("legacy", 1)]
    assert mw._touch_meta is False

    calls2 = []

    async def meta(uid, username=None, full_name=None):
        calls2.append((uid, username, full_name))

    mw2 = AuthMiddleware(settings=None, user_touch=meta)
    await mw2._touch(2, username="u2", full_name="n2")
    assert calls2 == [(2, "u2", "n2")]
    assert mw2._touch_meta is True

    mw3 = AuthMiddleware(settings=None, user_touch=meta)
    old = time.monotonic() - 3 * 86400
    mw3._last_touch = {i: old for i in range(5001)}
    await mw3._touch(9999, username="x", full_name="y")
    assert 9999 in mw3._last_touch
    assert len(mw3._last_touch) == 1


async def test_admin_send_segmented_retries_retry_after(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()
    await deps.settings_store.touch_user(222)

    class Bot:
        def __init__(self):
            self.attempts = 0
            self.sent = []

        async def send_message(self, uid, text, **kwargs):
            self.attempts += 1
            if self.attempts < 3:
                raise RetryAfter(1)
            self.sent.append((uid, text))

    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    import agenttg.telegram.admin_handlers as admin_module

    monkeypatch.setattr(admin_module.asyncio, "sleep", fake_sleep)
    bot = Bot()
    recipients, sent, failed = await _send_segmented(deps, bot, 111, "all", "سلام")
    assert 222 in recipients
    assert sent == 1 and failed == 0
    assert bot.attempts == 3
    assert sleeps == [1.0, 1.0]


def test_admin_runtime_root_prefers_cwd_logs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert _runtime_root() == _runtime_root.__globals__["PROJECT_ROOT"]
    (tmp_path / "logs").mkdir()
    assert _runtime_root() == tmp_path


async def test_close_resources_reverse_and_swallow():
    from agenttg.main import _close_resources

    order = []

    class Res:
        def __init__(self, name, fail=False):
            self.name = name
            self.fail = fail

        async def __aexit__(self, *args):
            order.append(self.name)
            if self.fail:
                raise RuntimeError("x")

    deps = SimpleNamespace(resources=[Res("a"), Res("b", fail=True), Res("c")])
    await _close_resources(deps)
    assert order == ["c", "b", "a"]


# ---------------------------------------------------------------- second-pass edge cases


async def test_online_callback_failed_status_race_keeps_paid_order_and_promo(
    settings, tmp_path, monkeypatch
):
    deps = await _deps(settings, tmp_path)
    _enable_online(settings, "zarinpal")
    await deps.growth.create_code(
        "RACE10", kind="discount", value=10, discount_type="percent", max_uses=1
    )
    order = await deps.payments.create_order(
        user_id=111,
        chat_id=111,
        package="starter",
        credits=5,
        method="online",
        amount_toman=49_000,
        provider="zarinpal",
        meta={"promo_code": "RACE10"},
    )
    await deps.payments.update_order(order["order_id"], authority="AUTH-RACE")
    assert (
        await deps.growth.reserve_discount(
            "RACE10", 111, order["order_id"], time.time() + 600
        )
    )[0] is True

    async def racing_set_status(order_id, status, **fields):
        # Another worker settles the order just before the failed-status update lands.
        await deps.payments.mark_paid(order_id)
        return False

    monkeypatch.setattr(deps.payments, "set_status", racing_set_status)
    result = await handle_online_callback(deps, {"Authority": "AUTH-RACE", "Status": "NOK"})
    assert result["ok"] is True
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    assert await deps.credits.balance(111) == 5
    assert (await deps.growth.get_code("RACE10"))["used_count"] == 1


async def test_online_gateway_malformed_responses_raise_gateway_error(monkeypatch):
    import agenttg.payments as payments_module

    async def fake_post(url, payload, headers=None):
        if "zarinpal" in url:
            return {"data": {"authority": "A1", "code": "not-a-number"}}
        return {"result": "not-a-number", "trackId": "T1"}

    monkeypatch.setattr(payments_module, "_http_post_json", fake_post)
    with pytest.raises(OnlineGatewayError):
        await OnlineGateway("zarinpal", "m", "https://cb").request(
            order_id="o1", amount_toman=1000, description="d"
        )
    with pytest.raises(OnlineGatewayError):
        await OnlineGateway("zibal", "m", "https://cb").request(
            order_id="o1", amount_toman=1000, description="d"
        )

    async def fake_verify(url, payload, headers=None):
        return {"result": "bad"}

    monkeypatch.setattr(payments_module, "_http_post_json", fake_verify)
    ok, _ref, _msg = await OnlineGateway("zibal", "m", "https://cb").verify(
        order_id="o1", amount_toman=1000, authority="T1"
    )
    assert ok is False


async def test_payment_search_handles_huge_digit_query(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    await store.create_order(
        user_id=123, chat_id=123, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await store.search("9" * 5000) == []
    assert len(await store.search("123")) == 1


async def test_fetch_trc20_transfers_tolerates_malformed_fields(monkeypatch):
    page = {
        "data": [
            {
                "transaction_id": "t1",
                "from": "A",
                "to": "B",
                "value": "100",
                "token_info": ["bad"],
                "block_timestamp": "oops",
            }
        ],
        "meta": {},
    }

    async def fake_get(url, params=None, headers=None):
        return page

    monkeypatch.setattr("agenttg.payments._http_get_json", fake_get)
    transfers = await fetch_trc20_transfers("TADDR")
    assert len(transfers) == 1
    assert transfers[0]["token"] == ""
    assert transfers[0]["timestamp"] == 0


async def test_poll_card_imap_keeps_unseen_on_transient_failure(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    _enable_card(settings)
    settings.payments.imap_host = "imap.example.com"
    settings.payments.imap_user = "u"
    settings.payments.imap_password = "p"
    import agenttg.payments as payments_module

    monkeypatch.setattr(
        payments_module,
        "_fetch_imap_messages",
        lambda p: [
            {
                "id": "1",
                "message_id": "m1",
                "subject": "bank",
                "sender": "bank",
                "body": "sms",
                "skip": False,
            }
        ],
    )
    marked: list[str] = []
    monkeypatch.setattr(payments_module, "_mark_imap_seen", lambda p, ids: marked.extend(ids))

    async def transient(*args, **kwargs):
        return {"ok": False, "reason": "store_unavailable"}

    monkeypatch.setattr(payments_module, "process_card_sms", transient)
    results = await poll_card_imap(deps, _Bot())
    assert results and results[0]["reason"] == "store_unavailable"
    assert marked == []

    async def terminal(*args, **kwargs):
        return {"ok": False, "reason": "order_not_payable"}

    monkeypatch.setattr(payments_module, "process_card_sms", terminal)
    await poll_card_imap(deps, _Bot())
    assert marked == ["1"]


async def test_cmd_forgetdoc_rejects_huge_digits(settings):
    deps = make_deps(settings)

    class Message:
        def __init__(self):
            self.replies = []

        async def reply_text(self, text, reply_markup=None, **kwargs):
            self.replies.append(text)

    message = Message()
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=1),
        effective_chat=SimpleNamespace(id=1, type="private"),
        message=message,
    )
    context = SimpleNamespace(args=["9" * 5000], bot_data={"deps": deps})
    await _cmd_forgetdoc(update, context)
    assert message.replies and "forgetdoc" in message.replies[0]


async def test_update_order_never_reverts_paid_or_canceled(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    order = await store.create_order(
        user_id=1, chat_id=1, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await store.mark_paid(order["order_id"]) is True
    assert await store.update_order(order["order_id"], status="awaiting_review") is False
    assert (await store.get(order["order_id"]))["status"] == "paid"

    canceled = await store.create_order(
        user_id=2, chat_id=2, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await store.cancel_order(canceled["order_id"], user_id=2) is True
    assert await store.update_order(canceled["order_id"], status="pending") is False
    assert (await store.get(canceled["order_id"]))["status"] == "canceled"


async def test_admin_reject_race_keeps_paid_order_and_promo(settings, tmp_path, monkeypatch):
    deps = await _deps(settings, tmp_path)
    await deps.growth.create_code(
        "REJ10", kind="discount", value=10, discount_type="percent", max_uses=1
    )
    order = await deps.payments.create_order(
        user_id=222,
        chat_id=222,
        package="starter",
        credits=5,
        method="card",
        amount_toman=49_000,
        meta={"promo_code": "REJ10"},
    )
    assert (
        await deps.growth.reserve_discount("REJ10", 222, order["order_id"], time.time() + 600)
    )[0] is True

    async def racing_set_status(order_id, status, **fields):
        await deps.payments.mark_paid(order_id)
        return False

    monkeypatch.setattr(deps.payments, "set_status", racing_set_status)
    text, _ = await on_admin_payment_action(deps, order["order_id"], 111, False, _Bot())
    assert "پرداخت شد" in text
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"
    assert await deps.growth.confirm_redemption("REJ10", 222, order["order_id"]) is True


async def test_pending_track_does_not_revert_paid_order(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    order = await deps.payments.create_order(
        user_id=222, chat_id=222, package="starter", credits=5, method="card", amount_toman=49_000
    )
    deps.user_state.setdefault(222, {})["awaiting_payment_track"] = order["order_id"]
    await deps.payments.mark_paid(order["order_id"])
    text = await on_pending_payment_track(deps, 222, "123456")
    assert "تأیید" in text
    assert (await deps.payments.get(order["order_id"]))["status"] == "paid"


async def test_start_user_ignores_negative_referrer(tmp_path):
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    balance, granted = await store.start_user(10, referrer_id=-5)
    assert granted is False and balance == WELCOME_CREDITS
    assert await store.balance(-5) == 0


async def test_post_init_tolerates_command_setup_failure(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings.db.sqlite_path = tmp_path / "core.db"

    class FailingBot:
        async def set_my_commands(self, commands, scope=None):
            raise RuntimeError("chat not found")

        async def set_chat_menu_button(self, menu_button=None):
            return None

    app = SimpleNamespace(bot_data={"settings": deps.settings, "deps": deps}, bot=FailingBot())
    await initialize_runtime(app)
    assert app.bot_data.get("_runtime_ready") is True
    assert "approvals" in app.bot_data and "journal" in app.bot_data


# ---------------------------------------------------------------- third-pass edge cases


async def test_set_status_never_changes_canceled_order(tmp_path):
    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    order = await store.create_order(
        user_id=1, chat_id=1, package="starter", credits=5, method="online", amount_toman=49_000
    )
    assert await store.cancel_order(order["order_id"], user_id=1) is True
    assert await store.set_status(order["order_id"], "failed") is False
    assert await store.set_status(order["order_id"], "pending") is False
    assert (await store.get(order["order_id"]))["status"] == "canceled"


async def test_online_callback_unknown_authority_does_not_fallback_to_order_id(
    settings, tmp_path, monkeypatch
):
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
    await deps.payments.update_order(order["order_id"], authority="AUTH-REAL")
    calls: list[dict] = []

    async def fake_verify(self, *, order_id, amount_toman, authority):
        calls.append({"order_id": order_id, "authority": authority})
        return True, "REF", "ok"

    monkeypatch.setattr(OnlineGateway, "verify", fake_verify)
    unknown = await handle_online_callback(
        deps,
        {"Authority": "AUTH-UNKNOWN", "order_id": order["order_id"], "Status": "OK"},
    )
    assert unknown["ok"] is False and calls == []
    mismatch = await handle_online_callback(
        deps,
        {"Authority": "AUTH-REAL", "order_id": "ord-other", "Status": "OK"},
    )
    assert mismatch["ok"] is False and calls == []
    assert (await deps.payments.get(order["order_id"]))["status"] == "pending"


async def test_find_crypto_order_uses_crypto_match_window(tmp_path, monkeypatch):
    import agenttg.payments as payments_module

    store = PaymentStore(tmp_path / "payments.db")
    await store.setup()
    order = await store.create_order(
        user_id=1,
        chat_id=1,
        package="starter",
        credits=5,
        method="crypto",
        amount_usdt=1.0,
        ttl_minutes=60,
    )
    created = float(order["created_at"])
    units = int(order["usdt_units"])
    assert await store.find_crypto_order(units, now=created + 30) is not None
    monkeypatch.setattr(payments_module, "CRYPTO_AMOUNT_TTL_SECONDS", 60)
    assert await store.find_crypto_order(units, now=created + 120) is None


async def test_gift_reservation_expiry_frees_cap_and_recovers_granted(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    credits = CreditStore(tmp_path / "credits.db")
    await credits.setup()
    now = time.time()
    await store.create_code("GIFTEXP", kind="gift", value=4, max_uses=1)
    async with aiosqlite.connect(tmp_path / "growth.db") as db:
        await db.execute(
            "INSERT INTO code_redemptions (code, user_id, kind, status, credits, expires_at, "
            "created_at) VALUES ('GIFTEXP', 1, 'gift', 'reserved', 4, ?, ?)",
            (now - 1, now - 100),
        )
        await db.commit()
    ok, _ = await store.redeem_gift("GIFTEXP", 2, credits, now=now)
    assert ok is True
    assert (await store.get_code("GIFTEXP"))["used_count"] == 1

    # کاربری که اعتبارش قبلاً واریز شده ولی رزروش منقضی شده، باید بتواند نهایی کند
    # بدون اینکه سقف استفاده رد شود.
    await store.create_code("GIFTREC", kind="gift", value=6, max_uses=1)
    async with aiosqlite.connect(tmp_path / "growth.db") as db:
        await db.execute(
            "INSERT INTO code_redemptions (code, user_id, kind, status, credits, expires_at, "
            "created_at) VALUES ('GIFTREC', 1, 'gift', 'reserved', 6, ?, ?)",
            (now - 1, now - 100),
        )
        await db.commit()
    balance, credited = await credits.add_payment_once(1, 6, "gift:GIFTREC:1")
    assert credited is True and balance == 6
    ok, _ = await store.redeem_gift("GIFTREC", 3, credits, now=now)
    assert ok is True
    assert (await store.get_code("GIFTREC"))["used_count"] == 1
    ok, _ = await store.redeem_gift("GIFTREC", 1, credits, now=now)
    assert ok is True
    assert (await store.get_code("GIFTREC"))["used_count"] == 1
    assert await credits.balance(1) == 6


async def test_late_discount_confirmation_respects_max_uses(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    await store.create_code(
        "CAP10", kind="discount", value=10, discount_type="percent", max_uses=1
    )
    exp = time.time() + 60
    assert (await store.reserve_discount("CAP10", 1, "ord-a", exp))[0] is True
    await store.release_expired_reservations(now=exp + 1)
    assert (
        await store.reserve_discount("CAP10", 2, "ord-b", exp + 100, now=exp + 2)
    )[0] is True
    assert await store.confirm_redemption("CAP10", 2, "ord-b") is True
    assert (await store.get_code("CAP10"))["used_count"] == 1
    assert await store.confirm_redemption("CAP10", 1, "ord-a") is True
    assert (await store.get_code("CAP10"))["used_count"] == 1
    assert (await store.check_discount("CAP10", 1, now=exp + 3))[0] is False


async def test_maintenance_runs_immediately_and_isolates_prune_failures(monkeypatch):
    import agenttg.main as main_module

    calls: list[str] = []

    class Usage:
        async def prune(self):
            calls.append("usage")
            raise RuntimeError("usage locked")

    class Reminders:
        async def prune(self):
            calls.append("reminders")

    class Payments:
        async def prune_seen_messages(self):
            calls.append("payments")

    deps = SimpleNamespace(usage_store=Usage(), reminders=Reminders(), payments=Payments())
    await main_module._run_maintenance_once(deps)
    assert calls == ["usage", "reminders", "payments"]

    loop_calls: list[str] = []

    async def fake_once(d):
        loop_calls.append("once")

    async def fake_sleep(delay):
        raise asyncio.CancelledError

    monkeypatch.setattr(main_module, "_run_maintenance_once", fake_once)
    monkeypatch.setattr(main_module.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await main_module._maintenance_loop(SimpleNamespace())
    assert loop_calls == ["once"]


async def test_admin_send_segmented_paces_large_broadcast(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()
    for uid in (222, 333, 444):
        await deps.settings_store.touch_user(uid)

    class Bot:
        def __init__(self):
            self.sent: list[int] = []

        async def send_message(self, uid, text, **kwargs):
            self.sent.append(uid)

    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    import agenttg.telegram.admin_handlers as admin_module

    monkeypatch.setattr(admin_module.asyncio, "sleep", fake_sleep)
    bot = Bot()
    recipients, sent, failed = await _send_segmented(deps, bot, 111, "all", "سلام")
    assert len(recipients) == 3 and sent == 3 and failed == 0
    assert sleeps == [admin_module.BROADCAST_SEND_DELAY_SECONDS] * 2
