"""Aggregated admin analytics, segments, user search, and profile (PTB-free)."""
from __future__ import annotations

import logging
import time

from agenttg.telegram.auth import is_admin, is_support

logger = logging.getLogger(__name__)

EMPTY_USAGE = {
    "days": 7,
    "total_input": 0,
    "total_output": 0,
    "total_tokens": 0,
    "total_cost": 0.0,
    "by_model": [],
    "daily": [],
}

SEGMENTS = ("all", "active", "inactive", "new", "payers", "non_payers")


def _pct(count: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(100.0 * count / total, 1)


async def _known_stats(store) -> dict:
    if store is None or not hasattr(store, "known_user_stats"):
        return {"total": 0, "active_24h": 0, "active_7d": 0, "new_7d": 0}
    try:
        return await store.known_user_stats()
    except Exception as exc:
        logger.debug("known stats failed: %s", exc)
        return {"total": 0, "active_24h": 0, "active_7d": 0, "new_7d": 0}


async def _paid_ids(deps) -> set[int]:
    store = getattr(deps, "payments", None)
    if store is None or not hasattr(store, "paid_user_ids"):
        return set()
    try:
        return set(await store.paid_user_ids())
    except Exception as exc:
        logger.debug("paid user ids failed: %s", exc)
        return set()


async def _stars_ids(deps) -> set[int]:
    credits = getattr(deps, "credits", None)
    if credits is None or not hasattr(credits, "ledger_user_ids"):
        return set()
    try:
        return set(await credits.ledger_user_ids("stars:"))
    except Exception as exc:
        logger.debug("stars user ids failed: %s", exc)
        return set()


async def _payer_ids(deps) -> set[int]:
    return await _paid_ids(deps) | await _stars_ids(deps)


async def _known_ids(deps) -> set[int] | None:
    """Set of known user IDs, or None when the store cannot list them."""
    store = getattr(deps, "settings_store", None)
    if store is None or not hasattr(store, "list_known_user_records"):
        return None
    try:
        return {int(r["user_id"]) for r in await store.list_known_user_records()}
    except Exception as exc:
        logger.debug("known ids failed: %s", exc)
        return None


async def _payment_counts(deps) -> dict[int, int]:
    counts: dict[int, int] = {}
    store = getattr(deps, "payments", None)
    if store is not None and hasattr(store, "paid_counts_by_user"):
        try:
            counts.update(await store.paid_counts_by_user())
        except Exception as exc:
            logger.debug("paid counts failed: %s", exc)
    credits = getattr(deps, "credits", None)
    if credits is not None and hasattr(credits, "ledger_counts_by_user"):
        try:
            for uid, count in (await credits.ledger_counts_by_user("stars:")).items():
                counts[int(uid)] = counts.get(int(uid), 0) + int(count)
        except Exception as exc:
            logger.debug("stars counts failed: %s", exc)
    return counts


async def _pay_stats(deps, now: float) -> dict:
    store = getattr(deps, "payments", None)
    if store is None or not hasattr(store, "revenue_stats"):
        return {
            "today": 0,
            "revenue_7d": 0,
            "revenue_30d": 0,
            "paid_today": 0,
            "paid_7d": 0,
            "paid_30d": 0,
            "usdt_30d": 0.0,
            "pending": 0,
            "awaiting_review": 0,
            "by_method_30d": {},
            "by_package_30d": {},
        }
    try:
        return await store.revenue_stats(now=now)
    except Exception as exc:
        logger.debug("revenue stats failed: %s", exc)
        return {
            "today": 0,
            "revenue_7d": 0,
            "revenue_30d": 0,
            "paid_today": 0,
            "paid_7d": 0,
            "paid_30d": 0,
            "usdt_30d": 0.0,
            "pending": 0,
            "awaiting_review": 0,
            "by_method_30d": {},
            "by_package_30d": {},
        }


async def _ticket_counts(deps) -> dict:
    support = getattr(deps, "support", None)
    if support is None:
        return {"open": 0, "pending": 0, "closed": 0}
    try:
        return await support.counts()
    except Exception as exc:
        logger.debug("ticket counts failed: %s", exc)
        return {"open": 0, "pending": 0, "closed": 0}


async def dashboard_data(deps, now: float | None = None) -> dict:
    """KPI dashboard data gathered from every real store (missing stores → zeros)."""
    now = time.time() if now is None else now
    store = getattr(deps, "settings_store", None)
    stats = await _known_stats(store)
    credits = getattr(deps, "credits", None)
    total_credits = 0
    if credits is not None and hasattr(credits, "total_credits"):
        try:
            total_credits = int(await credits.total_credits())
        except Exception:
            total_credits = 0
    blocked = 0
    if store is not None:
        try:
            if hasattr(store, "count_blocked"):
                blocked = int(await store.count_blocked())
        except Exception:
            blocked = 0
    pays = await _pay_stats(deps, now)
    tickets = await _ticket_counts(deps)
    payers = await _payer_ids(deps)
    known_ids = await _known_ids(deps)
    if known_ids is not None:
        payers &= known_ids
    active_codes = 0
    growth = getattr(deps, "growth", None)
    if growth is not None and hasattr(growth, "count_active_codes"):
        try:
            active_codes = int(await growth.count_active_codes(now=now))
        except TypeError:
            active_codes = int(await growth.count_active_codes())
        except Exception:
            active_codes = 0
    usage_store = getattr(deps, "usage_store", None)
    usage = None
    if usage_store is not None:
        try:
            usage = await usage_store.summary(7)
        except Exception:
            usage = None
    if not usage:
        usage = dict(EMPTY_USAGE)
    settings = deps.settings
    payments = getattr(settings, "payments", None)
    known_total = int(stats.get("total", 0))
    return {
        "users_total": known_total,
        "active_24h": int(stats.get("active_24h", 0)),
        "active_7d": int(stats.get("active_7d", 0)),
        "new_7d": int(stats.get("new_7d", 0)),
        "blocked": blocked,
        "total_credits": total_credits,
        "revenue_today": int(pays["today"]),
        "revenue_7d": int(pays["revenue_7d"]),
        "revenue_30d": int(pays["revenue_30d"]),
        "usdt_30d": float(pays["usdt_30d"]),
        "paid_orders_today": int(pays["paid_today"]),
        "paid_orders_7d": int(pays["paid_7d"]),
        "paid_orders_30d": int(pays["paid_30d"]),
        "pending_orders": int(pays["pending"]),
        "awaiting_review_orders": int(pays["awaiting_review"]),
        "tickets_open": int(tickets.get("open", 0)),
        "tickets_pending": int(tickets.get("pending", 0)),
        "payers": len(payers),
        "conversion_rate": _pct(len(payers), known_total),
        "active_codes": active_codes,
        "usage_7d": usage,
        "voice_mode": settings.voice.mode,
        "webapp_enabled": bool(settings.webapp.enabled),
        "main_model": settings.models.main,
        "utility_model": settings.models.utility,
        "card_ready": bool(getattr(payments, "card_ready", False)),
        "online_ready": bool(getattr(payments, "online_ready", False)),
        "crypto_ready": bool(getattr(payments, "crypto_ready", False)),
    }


async def funnel_data(deps, now: float | None = None) -> dict:
    """Sales funnel stages (percent base = total known users) + 30d breakdown."""
    now = time.time() if now is None else now
    store = getattr(deps, "settings_store", None)
    records: list[dict] = []
    if store is not None and hasattr(store, "list_known_user_records"):
        try:
            records = await store.list_known_user_records()
        except Exception:
            records = []
    known_ids = {int(r["user_id"]) for r in records}
    week_ago = now - 7 * 86400
    active_ids = {int(r["user_id"]) for r in records if float(r.get("last_seen") or 0) >= week_ago}

    credits = getattr(deps, "credits", None)
    credit_users: set[int] = set()
    if credits is not None and hasattr(credits, "users_with_debits"):
        try:
            credit_users = set(await credits.users_with_debits())
        except Exception:
            credit_users = set()
    payers = await _payer_ids(deps) & known_ids
    payment_counts = await _payment_counts(deps)
    repeat_payers = {
        uid for uid, count in payment_counts.items() if count >= 2 and uid in known_ids
    }
    credit_users &= known_ids

    pays = await _pay_stats(deps, now)
    stars_count = 0
    stars_credits = 0
    if credits is not None:
        try:
            if hasattr(credits, "stars_purchase_count"):
                stars_count = int(await credits.stars_purchase_count(30, now=now))
            if hasattr(credits, "stars_purchase_credits"):
                stars_credits = int(await credits.stars_purchase_credits(30, now=now))
        except Exception:
            stars_count = 0
            stars_credits = 0

    total = len(known_ids)
    stages_spec = (
        ("known", "کاربران شناخته‌شده", total),
        ("active_7d", "فعال ۷ روز", len(active_ids)),
        ("credit_users", "مصرف‌کنندهٔ اعتبار", len(credit_users)),
        ("payers", "خریدار", len(payers)),
        ("repeat_payers", "خریدار مکرر", len(repeat_payers)),
    )
    stages = [
        {"key": key, "label": label, "count": int(count), "pct": _pct(int(count), total)}
        for key, label, count in stages_spec
    ]
    return {
        "known_users": total,
        "active_7d": len(active_ids),
        "credit_users": len(credit_users),
        "payers": len(payers),
        "repeat_payers": len(repeat_payers),
        "stages": stages,
        "revenue_7d": int(pays["revenue_7d"]),
        "revenue_30d": int(pays["revenue_30d"]),
        "usdt_30d": float(pays["usdt_30d"]),
        "by_method_30d": pays["by_method_30d"],
        "by_package_30d": pays["by_package_30d"],
        "stars_30d": {"count": stars_count, "credits": stars_credits},
    }


async def segment_user_ids(
    deps, segment: str, exclude: int | None = None, now: float | None = None
) -> list[int]:
    """Resolve a broadcast segment to sorted user IDs (blocked/sender always removed)."""
    segment = (segment or "all").strip().lower()
    if segment not in SEGMENTS:
        return []
    now = time.time() if now is None else now
    week_ago = now - 7 * 86400
    store = getattr(deps, "settings_store", None)
    records: list[dict] = []
    if store is not None and hasattr(store, "list_known_user_records"):
        try:
            records = await store.list_known_user_records()
        except Exception:
            records = []
    known = {int(r["user_id"]) for r in records}
    active = {int(r["user_id"]) for r in records if float(r.get("last_seen") or 0) >= week_ago}
    new = {int(r["user_id"]) for r in records if float(r.get("first_seen") or 0) >= week_ago}
    payers = await _payer_ids(deps) & known

    if segment == "all":
        result = set(known)
        credits = getattr(deps, "credits", None)
        if credits is not None and hasattr(credits, "balance_user_ids"):
            try:
                result |= set(await credits.balance_user_ids())
            except Exception:
                pass
        bot_settings = deps.settings.bot
        result |= set(bot_settings.allowed_user_ids)
        result |= set(bot_settings.admin_ids)
        result |= set(bot_settings.support_ids)
    elif segment == "active":
        result = active
    elif segment == "inactive":
        result = known - active
    elif segment == "new":
        result = new
    elif segment == "payers":
        result = payers
    else:  # non_payers
        result = known - payers

    if store is not None:
        try:
            blocked = {int(r["user_id"]) for r in await store.list_blocked(100000)}
            result -= blocked
        except Exception:
            pass
    if exclude is not None:
        result.discard(int(exclude))
    return sorted(int(uid) for uid in result)


async def search_users(deps, query: str, limit: int = 8) -> list[dict]:
    store = getattr(deps, "settings_store", None)
    if store is None or not hasattr(store, "search_users"):
        return []
    try:
        return await store.search_users(query, limit=limit)
    except Exception as exc:
        logger.debug("user search failed: %s", exc)
        return []


async def user_profile(deps, user_id: int) -> dict:
    """Everything the admin panel needs for one user profile card."""
    uid = int(user_id)
    store = getattr(deps, "settings_store", None)
    known = None
    blocked = False
    blocked_reason = None
    settings_data: dict = {}
    if store is not None:
        if hasattr(store, "get_known_user"):
            try:
                known = await store.get_known_user(uid)
            except Exception:
                known = None
        try:
            blocked = bool(await store.is_blocked(uid))
        except Exception:
            blocked = False
        if blocked and hasattr(store, "blocked_reason"):
            try:
                blocked_reason = await store.blocked_reason(uid)
            except Exception:
                blocked_reason = None
        try:
            settings_data = await store.get(uid)
        except Exception:
            settings_data = {}

    if is_admin(deps.settings, uid):
        role = "admin"
    elif is_support(deps.settings, uid):
        role = "support"
    else:
        role = "user"

    balance = 0
    ledger: list[dict] = []
    credits = getattr(deps, "credits", None)
    if credits is not None:
        try:
            balance = int(await credits.balance(uid))
            if hasattr(credits, "history"):
                ledger = await credits.history(uid, 5)
        except Exception:
            balance = 0
            ledger = []

    orders: list[dict] = []
    paid_total_toman = 0
    paid_count = 0
    payments = getattr(deps, "payments", None)
    if payments is not None:
        try:
            orders = await payments.list_user_orders(uid, 5)
            if hasattr(payments, "paid_summary"):
                paid_count, paid_total_toman = await payments.paid_summary(uid)
            else:
                all_orders = await payments.list_user_orders(uid, 1000)
                paid = [o for o in all_orders if o.get("status") == "paid"]
                paid_count = len(paid)
                paid_total_toman = sum(int(o.get("amount_toman") or 0) for o in paid)
        except Exception:
            orders = []
            paid_total_toman = 0
            paid_count = 0

    usage = {"input": 0, "output": 0, "total": 0, "cost": 0.0, "calls": 0}
    usage_store = getattr(deps, "usage_store", None)
    if usage_store is not None and hasattr(usage_store, "user_summary"):
        try:
            usage = await usage_store.user_summary(uid, 7)
        except Exception:
            pass

    tickets_count = 0
    last_ticket = None
    support = getattr(deps, "support", None)
    if support is not None:
        try:
            if hasattr(support, "count_for_user"):
                tickets_count = int(await support.count_for_user(uid))
            if hasattr(support, "list_for_user"):
                rows = await support.list_for_user(uid, limit=1)
                last_ticket = rows[0] if rows else None
        except Exception:
            tickets_count = 0
            last_ticket = None

    return {
        "user_id": uid,
        "known": known,
        "blocked": blocked,
        "blocked_reason": blocked_reason,
        "role": role,
        "settings": settings_data,
        "balance": balance,
        "ledger": ledger,
        "orders": orders,
        "paid_count": paid_count,
        "paid_total_toman": paid_total_toman,
        "usage_7d": usage,
        "tickets_count": tickets_count,
        "last_ticket": last_ticket,
    }
