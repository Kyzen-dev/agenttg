"""Admin analytics service: dashboard KPIs, funnel, segments, search/profile, reporting."""
from __future__ import annotations

from datetime import datetime

import aiosqlite

from agenttg.admin_service import (
    dashboard_data,
    funnel_data,
    search_users,
    segment_user_ids,
    user_profile,
)
from agenttg.economy import CreditStore
from agenttg.growth import GrowthStore
from agenttg.payments import PaymentStore
from agenttg.support import SupportStore
from agenttg.usage import UsageStore
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import make_deps


def _noon_now() -> float:
    return datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()


async def _deps(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "user_settings.db")
    await deps.settings_store.setup()
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.payments = PaymentStore(tmp_path / "payments.db")
    await deps.payments.setup()
    deps.support = SupportStore(tmp_path / "support.db")
    await deps.support.setup()
    deps.growth = GrowthStore(tmp_path / "growth.db")
    await deps.growth.setup()
    deps.usage_store = UsageStore(tmp_path / "usage.db")
    await deps.usage_store.setup()
    return deps


async def _paid_order(deps, *, uid, package, method, amount_toman, amount_usdt=None, paid_at, credits=20):
    order = await deps.payments.create_order(
        user_id=uid,
        chat_id=uid,
        package=package,
        credits=credits,
        method=method,
        amount_toman=amount_toman,
        amount_usdt=amount_usdt,
    )
    await deps.payments.mark_paid(order["order_id"])
    await deps.payments.update_order(order["order_id"], paid_at=paid_at)
    return await deps.payments.get(order["order_id"])


async def test_economy_ledger_reporting_helpers(tmp_path):
    credits = CreditStore(tmp_path / "credits.db")
    await credits.setup()
    await credits.add_payment_once(10, 20, "stars:plus:10:chg1")
    await credits.add_payment_once(20, 5, "stars:starter:20:chg2")
    await credits.add(30, 3, "welcome")
    assert await credits.spend(30, 1, "image") is True

    assert await credits.ledger_user_ids("stars:") == {10, 20}
    assert await credits.ledger_counts_by_user("stars:") == {10: 1, 20: 1}
    assert await credits.users_with_debits() == {30}
    assert await credits.balance_user_ids() == {10, 20, 30}
    assert await credits.stars_purchase_count(30) == 2
    assert await credits.stars_purchase_credits(30) == 25


async def test_payment_store_revenue_search_and_paid_users(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    store = deps.payments
    now = _noon_now()

    today_order = await _paid_order(
        deps, uid=10, package="plus", method="online", amount_toman=149_000, paid_at=now - 60
    )
    week_order = await _paid_order(
        deps, uid=20, package="starter", method="card", amount_toman=49_000, paid_at=now - 2 * 86400
    )
    crypto_order = await _paid_order(
        deps,
        uid=30,
        package="pro",
        method="crypto",
        amount_toman=399_000,
        amount_usdt=8.0,
        paid_at=now - 10 * 86400,
    )
    old_order = await _paid_order(
        deps, uid=40, package="pro", method="online", amount_toman=399_000, paid_at=now - 40 * 86400
    )
    await store.create_order(
        user_id=50, chat_id=50, package="starter", credits=5, method="online", amount_toman=49_000
    )
    review_src = await store.create_order(
        user_id=60, chat_id=60, package="starter", credits=5, method="card", amount_toman=49_000
    )
    await store.set_status(review_src["order_id"], "awaiting_review")

    stats = await store.revenue_stats(now=now)
    assert stats["today"] == 149_000
    assert stats["revenue_7d"] == 149_000 + int(week_order["amount_toman"])
    assert stats["revenue_30d"] == (
        149_000
        + int(week_order["amount_toman"])
        + int(crypto_order["amount_toman"])
    )
    assert stats["paid_today"] == 1
    assert stats["paid_7d"] == 2
    assert stats["paid_30d"] == 3
    assert stats["usdt_30d"] == round(float(crypto_order["amount_usdt"]), 6)
    assert stats["pending"] == 1
    assert stats["awaiting_review"] == 1
    assert stats["by_method_30d"]["online"]["count"] == 1
    assert stats["by_method_30d"]["card"]["count"] == 1
    assert stats["by_method_30d"]["crypto"]["count"] == 1
    assert stats["by_package_30d"]["pro"]["count"] == 1
    assert stats["by_package_30d"]["plus"]["count"] == 1

    assert await store.paid_user_ids() == [10, 20, 30, 40]
    assert await store.paid_counts_by_user() == {10: 1, 20: 1, 30: 1, 40: 1}

    found = await store.search(str(today_order["order_id"]))
    assert [o["order_id"] for o in found] == [today_order["order_id"]]
    found = await store.search("50")
    assert any(o["user_id"] == 50 for o in found)
    found = await store.search("plus", status="paid")
    assert {o["order_id"] for o in found} >= {today_order["order_id"]}
    assert old_order["order_id"] not in {o["order_id"] for o in found}

    meta_order = await store.create_order(
        user_id=70,
        chat_id=70,
        package="starter",
        credits=5,
        method="online",
        amount_toman=49_000,
        meta={"promo_code": "OFF10", "base_toman": 49_000},
    )
    assert '"promo_code": "OFF10"' in str(meta_order["meta"])


async def test_dashboard_data_aggregates_real_stores(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    now = _noon_now()
    for uid in (10, 20, 30, 40):
        await deps.settings_store.touch_user(uid, username=f"user{uid}", full_name=f"نام {uid}")
    async with aiosqlite.connect(tmp_path / "user_settings.db") as db:
        for uid, first, last in (
            (10, now - 1000, now - 1000),
            (20, now - 7200, now - 7200),
            (30, now - 10 * 86400, now - 2 * 86400),
            (40, now - 60 * 86400, now - 30 * 86400),
        ):
            await db.execute(
                "UPDATE known_users SET first_seen=?, last_seen=? WHERE user_id=?",
                (first, last, uid),
            )
        await db.commit()
    await deps.settings_store.block(40, "اسپم")
    await deps.credits.ensure_welcome(10)
    await deps.credits.ensure_welcome(20)
    await deps.credits.spend(10, 1, "image")

    await _paid_order(deps, uid=10, package="plus", method="online", amount_toman=149_000, paid_at=now - 60)
    await _paid_order(
        deps, uid=20, package="starter", method="card", amount_toman=49_000, paid_at=now - 2 * 86400
    )
    crypto = await _paid_order(
        deps,
        uid=30,
        package="pro",
        method="crypto",
        amount_toman=399_000,
        amount_usdt=8.0,
        paid_at=now - 10 * 86400,
    )
    await deps.payments.create_order(
        user_id=50, chat_id=50, package="starter", credits=5, method="online", amount_toman=49_000
    )
    await deps.credits.add_payment_once(20, 20, "stars:plus:20:chg1")
    await deps.support.create_ticket(10, "سوال")
    ticket2 = await deps.support.create_ticket(20, "مشکل")
    await deps.support.add_staff_message(ticket2["id"], 111, "پاسخ")
    await deps.growth.create_code("OFF10", kind="discount", value=10, discount_type="percent")
    await deps.growth.create_code("GIFT3", kind="gift", value=3)
    await deps.usage_store.record(10, "gpt-4o-mini", 100, 50, 0.002)

    data = await dashboard_data(deps, now=now)
    assert data["users_total"] == 4
    assert data["active_24h"] == 2
    assert data["active_7d"] == 3
    assert data["new_7d"] == 2
    assert data["blocked"] == 1
    assert data["total_credits"] == (3 - 1) + (3 + 20)
    assert data["revenue_today"] == 149_000
    assert data["revenue_7d"] == 149_000 + int(
        (await deps.payments.list_user_orders(20, 1))[0]["amount_toman"]
    )
    assert data["revenue_30d"] == (
        149_000
        + int((await deps.payments.list_user_orders(20, 1))[0]["amount_toman"])
        + int(crypto["amount_toman"])
    )
    assert data["usdt_30d"] == round(float(crypto["amount_usdt"]), 6)
    assert data["paid_orders_today"] == 1
    assert data["paid_orders_7d"] == 2
    assert data["paid_orders_30d"] == 3
    assert data["pending_orders"] == 1
    assert data["awaiting_review_orders"] == 0
    assert data["tickets_open"] == 1
    assert data["tickets_pending"] == 1
    assert data["payers"] == 3  # users 10, 20, 30 (20 paid with stars too)
    assert data["conversion_rate"] == 75.0
    assert data["active_codes"] == 2
    assert data["usage_7d"]["total_tokens"] == 150
    assert data["main_model"] == deps.settings.models.main
    assert data["webapp_enabled"] is False

    # Missing stores degrade to zeros instead of failing.
    bare = make_deps(settings)
    empty = await dashboard_data(bare, now=now)
    assert empty["users_total"] == 0
    assert empty["revenue_30d"] == 0
    assert empty["tickets_open"] == 0


async def test_funnel_segments_search_and_profile(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    now = _noon_now()
    for uid, name, uname in ((10, "علی", "ali"), (20, "مریم", "maryam"), (30, "رضا", "reza"), (40, "سارا", "sara")):
        await deps.settings_store.touch_user(uid, username=uname, full_name=name)
    async with aiosqlite.connect(tmp_path / "user_settings.db") as db:
        for uid, first, last in (
            (10, now - 1000, now - 1000),
            (20, now - 7200, now - 7200),
            (30, now - 10 * 86400, now - 2 * 86400),
            (40, now - 60 * 86400, now - 30 * 86400),
        ):
            await db.execute(
                "UPDATE known_users SET first_seen=?, last_seen=? WHERE user_id=?",
                (first, last, uid),
            )
        await db.commit()
    await deps.settings_store.block(40, "اسپم")
    await deps.credits.ensure_welcome(10)
    await deps.credits.spend(10, 1, "image")
    await _paid_order(deps, uid=10, package="plus", method="online", amount_toman=149_000, paid_at=now - 60)
    await _paid_order(
        deps, uid=10, package="starter", method="online", amount_toman=49_000, paid_at=now - 2 * 86400
    )
    await deps.credits.add_payment_once(20, 20, "stars:plus:20:chg1")
    await deps.support.create_ticket(10, "مشکل پرداخت")
    await deps.support.create_ticket(10, "تیکت قدیمی")
    await deps.settings_store.set(10, voice_mode="on")

    funnel = await funnel_data(deps, now=now)
    counts = {stage["key"]: stage for stage in funnel["stages"]}
    assert counts["known"]["count"] == 4
    assert counts["known"]["pct"] == 100.0
    assert counts["active_7d"]["count"] == 3
    assert counts["active_7d"]["pct"] == 75.0
    assert counts["credit_users"]["count"] == 1
    assert counts["payers"]["count"] == 2
    assert counts["repeat_payers"]["count"] == 1
    assert counts["payers"]["pct"] == 50.0
    assert funnel["stars_30d"]["count"] == 1
    assert funnel["stars_30d"]["credits"] == 20
    assert funnel["by_method_30d"]["online"]["count"] == 2
    assert funnel["revenue_7d"] == 149_000 + 49_000

    blocked = {40}
    assert set(await segment_user_ids(deps, "all")) >= {10, 20, 30, 111}
    assert 40 not in set(await segment_user_ids(deps, "all"))
    assert set(await segment_user_ids(deps, "active", exclude=111)) == {10, 20, 30}
    assert set(await segment_user_ids(deps, "inactive")) == set()
    assert blocked.isdisjoint(set(await segment_user_ids(deps, "inactive")))
    assert set(await segment_user_ids(deps, "new")) == {10, 20}
    assert set(await segment_user_ids(deps, "payers")) == {10, 20}
    assert set(await segment_user_ids(deps, "non_payers")) == {30}
    assert await segment_user_ids(deps, "unknown") == []

    assert [u["user_id"] for u in await search_users(deps, "@ali")] == [10]
    assert [u["user_id"] for u in await search_users(deps, "مریم")] == [20]
    assert [u["user_id"] for u in await search_users(deps, "10")] == [10]
    assert await search_users(deps, "") == []

    profile = await user_profile(deps, 10)
    assert profile["user_id"] == 10
    assert profile["known"]["full_name"] == "علی"
    assert profile["blocked"] is False
    assert profile["role"] == "user"
    assert profile["settings"]["voice_mode"] == "on"
    assert profile["balance"] == 2
    assert len(profile["ledger"]) == 2
    assert len(profile["orders"]) == 2
    assert profile["paid_total_toman"] == 149_000 + 49_000
    assert profile["tickets_count"] == 2
    assert profile["last_ticket"] is not None
    assert profile["last_ticket"]["last_message"] in ("مشکل پرداخت", "تیکت قدیمی")

    admin_profile = await user_profile(deps, 111)
    assert admin_profile["role"] == "admin"
    assert admin_profile["known"] is None
    assert admin_profile["balance"] == 0
