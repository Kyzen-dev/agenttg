"""Promo/gift codes and broadcast history store."""
from __future__ import annotations

import time

from agenttg.economy import CreditStore
from agenttg.growth import GrowthStore, discount_amounts


async def _growth(tmp_path):
    store = GrowthStore(tmp_path / "growth.db")
    await store.setup()
    return store


async def _credits(tmp_path):
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    return store


async def test_create_code_validation_normalization_and_listing(tmp_path):
    store = await _growth(tmp_path)
    ok, _ = await store.create_code("bad code!", kind="gift", value=5)
    assert ok is False
    ok, _ = await store.create_code("ab", kind="gift", value=5)
    assert ok is False
    ok, _ = await store.create_code("GIFT10", kind="gift", value=0)
    assert ok is False
    ok, _ = await store.create_code("GIFT10", kind="gift", value=1001)
    assert ok is False
    ok, _ = await store.create_code("PCT10", kind="discount", value=91, discount_type="percent")
    assert ok is False
    ok, _ = await store.create_code("FIX10", kind="discount", value=999, discount_type="fixed")
    assert ok is False
    ok, _ = await store.create_code("FIX10", kind="discount", value=2000, discount_type="percent")
    assert ok is False

    ok, msg = await store.create_code(
        "  nowruz20 ", kind="discount", value=20, discount_type="percent",
        max_uses=10, expires_days=30, created_by=111,
    )
    assert ok is True
    assert "NOWRUZ20" in msg
    row = await store.get_code("nowruz20")
    assert row is not None
    assert row["code"] == "NOWRUZ20"
    assert row["kind"] == "discount"
    assert row["discount_type"] == "percent"
    assert row["value"] == 20
    assert row["max_uses"] == 10
    assert row["used_count"] == 0
    assert row["active"] == 1
    assert row["expires_at"] > time.time() + 29 * 86400

    dup_ok, dup_msg = await store.create_code("Nowruz20", kind="gift", value=3)
    assert dup_ok is False
    assert "قبلاً" in dup_msg

    ok, _ = await store.create_code("FIX50", kind="discount", value=50_000, discount_type="fixed")
    assert ok is True
    ok, _ = await store.create_code("GIFT3", kind="gift", value=3, max_uses=1, created_by=111)
    assert ok is True

    codes = await store.list_codes(limit=10)
    assert {c["code"] for c in codes} == {"NOWRUZ20", "FIX50", "GIFT3"}
    assert await store.count_active_codes() == 3

    assert await store.set_active("gift3", False) is True
    assert (await store.get_code("GIFT3"))["active"] == 0
    assert await store.count_active_codes() == 2
    assert await store.set_active("NOPE", True) is False


async def test_check_discount_rules(tmp_path):
    store = await _growth(tmp_path)
    await store.create_code("OFF20", kind="discount", value=20, discount_type="percent", max_uses=1)
    await store.create_code("OLD", kind="discount", value=10, discount_type="percent", expires_days=1)
    await store.create_code("GIFT1", kind="gift", value=1)

    ok, _ = await store.check_discount("missing", 10)
    assert ok is False
    ok, msg = await store.check_discount("GIFT1", 10)
    assert ok is False and "تخفیف" in str(msg)
    ok, row = await store.check_discount("off20", 10)
    assert ok is True and row["code"] == "OFF20"

    future = time.time() + 2 * 86400
    ok, msg = await store.check_discount("OLD", 10, now=future)
    assert ok is False and "منقضی" in str(msg)

    await store.set_active("OFF20", False)
    ok, msg = await store.check_discount("OFF20", 10)
    assert ok is False
    await store.set_active("OFF20", True)

    ok, _ = await store.reserve_discount("OFF20", 10, "ord-1", time.time() + 60)
    assert ok is True
    ok, msg = await store.check_discount("OFF20", 10)
    assert ok is False and "استفاده" in str(msg)
    # other user hits used_count(0)+reservation(1) >= max_uses(1)
    ok, msg = await store.reserve_discount("OFF20", 20, "ord-2", time.time() + 60)
    assert ok is False and "سقف" in str(msg)


def test_discount_amounts_percent_and_fixed():
    percent = {"kind": "discount", "discount_type": "percent", "value": 20}
    toman, usdt = discount_amounts("plus", percent)
    assert toman == int(round(149_000 * 0.8))
    assert usdt == round(3.0 * 0.8, 3)

    fixed = {"kind": "discount", "discount_type": "fixed", "value": 50_000}
    toman, usdt = discount_amounts("plus", fixed)
    assert toman == 99_000
    assert usdt == round(3.0 * (99_000 / 149_000), 3)
    # fixed discounts never push toman below 1000 and USDT stays at least 0.001
    huge = {"kind": "discount", "discount_type": "fixed", "value": 10_000_000}
    toman2, usdt2 = discount_amounts("starter", huge)
    assert toman2 == 1000
    assert usdt2 >= 0.001


async def test_reserve_confirm_release_and_expiry(tmp_path):
    store = await _growth(tmp_path)
    await store.create_code("OFF25", kind="discount", value=25, discount_type="percent", max_uses=2)
    exp = time.time() + 60
    ok, _ = await store.reserve_discount("OFF25", 1, "ord-1", exp)
    assert ok is True
    # unique order id: same order cannot reserve twice
    ok, _ = await store.reserve_discount("OFF25", 2, "ord-1", exp)
    assert ok is False

    ok, _ = await store.reserve_discount("OFF25", 2, "ord-2", exp)
    assert ok is True
    # max 2 includes reservations
    ok, _ = await store.reserve_discount("OFF25", 3, "ord-3", exp)
    assert ok is False

    assert await store.confirm_redemption("OFF25", 1, "ord-1") is True
    assert (await store.get_code("OFF25"))["used_count"] == 1
    # idempotent second confirm does not increment again
    assert await store.confirm_redemption("OFF25", 1, "ord-1") is True
    assert (await store.get_code("OFF25"))["used_count"] == 1

    # release only removes reserved, not used
    assert await store.release_redemption("ord-1") is False
    assert await store.release_redemption("ord-2") is True
    # capacity is free again after release
    ok, _ = await store.reserve_discount("OFF25", 3, "ord-3", exp)
    assert ok is True

    # expired reservations are released
    await store.release_expired_reservations(now=exp + 1)
    ok, _ = await store.reserve_discount("OFF25", 4, "ord-4", exp + 100, now=exp + 2)
    assert ok is True
    assert await store.confirm_redemption("OFF25", 4, "missing") is False
    assert await store.release_redemption("missing") is False


async def test_redeem_gift_idempotent_cap_and_compensation(tmp_path):
    store = await _growth(tmp_path)
    credits = await _credits(tmp_path)
    await store.create_code("GIFT3", kind="gift", value=3, max_uses=2)
    await store.create_code("ONCE", kind="gift", value=5)
    await store.create_code("OLDGIFT", kind="gift", value=2, expires_days=1)

    ok, msg = await store.redeem_gift("GIFT3", 10, credits)
    assert ok is True and "۳" in msg
    assert await credits.balance(10) == 3
    ok, msg = await store.redeem_gift("GIFT3", 10, credits)
    assert ok is False and "قبلاً" in msg
    assert await credits.balance(10) == 3

    ok, _ = await store.redeem_gift("GIFT3", 20, credits)
    assert ok is True
    ok, msg = await store.redeem_gift("GIFT3", 30, credits)
    assert ok is False and "سقف" in str(msg)

    future = time.time() + 2 * 86400
    ok, msg = await store.redeem_gift("OLDGIFT", 10, credits, now=future)
    assert ok is False and "منقضی" in str(msg)

    # unexpected failure after reservation must roll back redemption and counter
    class BrokenCredits:
        async def add_payment_once(self, *a, **kw):
            raise RuntimeError("boom")

    ok, msg = await store.redeem_gift("ONCE", 40, BrokenCredits())
    assert ok is False
    row = await store.get_code("ONCE")
    assert row["used_count"] == 0
    # the user can try again later because compensation removed the used row
    ok, _ = await store.redeem_gift("ONCE", 40, credits)
    assert ok is True
    assert await credits.balance(40) == 5


async def test_broadcast_history(tmp_path):
    store = await _growth(tmp_path)
    first = await store.record_broadcast(111, "all", "سلام", 10, 9, 1)
    second = await store.record_broadcast(111, "payers", "ویژه", 3, 3, 0)
    assert first != second
    rows = await store.list_broadcasts(limit=10)
    assert [r["segment"] for r in rows] == ["payers", "all"]
    assert rows[0]["recipients_count"] == 3
    assert rows[1]["sent"] == 9 and rows[1]["failed"] == 1
