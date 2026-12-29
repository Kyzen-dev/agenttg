"""Alternative payment rails: card-to-card (SMS/IMAP/webhook), online gateway, USDT-TRC20.

Every method is optional and self-contained: orders live in ``payments.db`` and credits are
issued idempotently through ``CreditStore.add_payment_once`` with a unique ``order:<id>`` reason.
"""
from __future__ import annotations

import asyncio
import email
import hashlib
import hmac
import html
import imaplib
import json
import logging
import re
import secrets
import time
from datetime import datetime
from email import policy
from pathlib import Path
from uuid import uuid4

import aiosqlite

from agenttg.config import PaymentsSettings

logger = logging.getLogger(__name__)

TRC20_USDT_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
TRONGRID_TRC20_URL = "https://api.trongrid.io/v1/accounts/{address}/transactions/trc20"
# پنجرهٔ تطبیق پرداخت دیرهنگام برای مبلغ یکتا (سفارش ممکن است منقضی شده باشد ولی واریز دیر رسیده).
CARD_AMOUNT_TTL_SECONDS = 24 * 3600
CRYPTO_AMOUNT_TTL_SECONDS = 24 * 3600


def _match_window_seconds(method: str) -> int:
    return CRYPTO_AMOUNT_TTL_SECONDS if method == "crypto" else CARD_AMOUNT_TTL_SECONDS

_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_ASCII_TO_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    chat_id INTEGER,
    package TEXT NOT NULL,
    credits INTEGER NOT NULL,
    method TEXT NOT NULL,
    amount_toman INTEGER,
    amount_usdt REAL,
    usdt_units INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT,
    authority TEXT,
    payment_url TEXT,
    tx_hash TEXT,
    ref_code TEXT,
    track_code TEXT,
    meta TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    paid_at REAL
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (method, status);
CREATE INDEX IF NOT EXISTS idx_orders_amount ON orders (method, amount_toman, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_authority
    ON orders (authority) WHERE authority IS NOT NULL;
CREATE TABLE IF NOT EXISTS seen_messages (
    source TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    body TEXT,
    received_at REAL NOT NULL,
    matched_order TEXT,
    PRIMARY KEY (source, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_seen_received ON seen_messages (received_at);
"""

_UPDATABLE_FIELDS = {
    "status",
    "provider",
    "authority",
    "payment_url",
    "tx_hash",
    "ref_code",
    "track_code",
    "meta",
    "amount_toman",
    "amount_usdt",
    "usdt_units",
    "chat_id",
    "paid_at",
}


def _fa_num(value) -> str:
    return str(value).translate(_ASCII_TO_FA)


def _to_ascii_digits(text: str) -> str:
    return (text or "").translate(_FA_DIGITS)


def _clean_int(raw: str) -> int | None:
    value = _to_ascii_digits(raw).strip()
    if not value:
        return None
    value = value.replace("٬", ",").replace("،", ",").replace(" ", "")
    # جداکنندهٔ هزارگان و ممیزهای صفر را حذف کن
    if "." in value:
        whole, _, frac = value.partition(".")
        if set(frac) <= {"0"}:
            value = whole
        else:
            try:
                return int(round(float(value.replace(",", ""))))
            except ValueError:
                return None
    digits = value.replace(",", "")
    if not digits.isdigit():
        return None
    return int(digits)


class PaymentStore:
    """SQLite persistence for payment orders and deduplicated incoming SMS/transactions."""

    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db, timeout=10) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def _connect(self) -> aiosqlite.Connection:
        db = await aiosqlite.connect(self._db, timeout=10)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA busy_timeout=10000")
        return db

    async def create_order(
        self,
        *,
        user_id: int,
        chat_id: int | None,
        package: str,
        credits: int,
        method: str,
        amount_toman: int | None = None,
        amount_usdt: float | None = None,
        ttl_minutes: int = 30,
        provider: str | None = None,
        meta: dict | None = None,
        order_id: str | None = None,
    ) -> dict:
        now = time.time()
        order_id = order_id or f"ord-{uuid4().hex[:10]}"
        usdt_units: int | None = None
        expires_at = now + max(1, int(ttl_minutes)) * 60
        db = await self._connect()
        try:
            # انتخاب مبلغ یکتا و درج سفارش در یک تراکنش نوشتن تا درخواست‌های هم‌زمان
            # هرگز مبلغ یکسان نگیرند (وگرنه واریز به سفارش اشتباه نسبت داده می‌شود).
            await db.execute("BEGIN IMMEDIATE")
            try:
                if method == "card" and amount_toman is not None:
                    amount_toman = await self._unique_card_amount(
                        int(amount_toman), now, db=db
                    )
                if method == "crypto" and amount_usdt is not None:
                    amount_usdt, usdt_units = await self._unique_crypto_amount(
                        float(amount_usdt), now, db=db
                    )
                elif amount_usdt is not None:
                    usdt_units = int(round(float(amount_usdt) * 1_000_000))
                await db.execute(
                    "INSERT INTO orders (order_id, user_id, chat_id, package, credits, method, "
                    "amount_toman, amount_usdt, usdt_units, status, provider, meta, created_at, "
                    "updated_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?, ?, ?, ?, ?)",
                    (
                        order_id,
                        int(user_id),
                        int(chat_id) if chat_id is not None else None,
                        package,
                        int(credits),
                        method,
                        int(amount_toman) if amount_toman is not None else None,
                        amount_usdt,
                        usdt_units,
                        provider,
                        json.dumps(meta or {}, ensure_ascii=False),
                        now,
                        now,
                        expires_at,
                    ),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        finally:
            await db.close()
        order = await self.get(order_id)
        assert order is not None
        return order

    async def _recent_used_amounts(
        self, method: str, column: str, now: float, db: aiosqlite.Connection | None = None
    ) -> set[int]:
        own = db is None
        conn = db if db is not None else await self._connect()
        try:
            async with conn.execute(
                f"SELECT {column} FROM orders WHERE method=? AND status != 'canceled' "
                "AND created_at >= ? AND " + column + " IS NOT NULL",
                (method, now - _match_window_seconds(method)),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            if own:
                await conn.close()
        return {int(row[0]) for row in rows if row[0] is not None}

    async def _unique_card_amount(
        self, base_toman: int, now: float, db: aiosqlite.Connection | None = None
    ) -> int:
        used = await self._recent_used_amounts("card", "amount_toman", now, db=db)
        for _ in range(120):
            candidate = base_toman + 100 + secrets.randbelow(900)
            if candidate not in used:
                return candidate
        step = 1000
        candidate = base_toman + step
        while candidate in used:
            candidate += 1
        return candidate

    async def _unique_crypto_amount(
        self, base_usdt: float, now: float, db: aiosqlite.Connection | None = None
    ) -> tuple[float, int]:
        used = await self._recent_used_amounts("crypto", "usdt_units", now, db=db)
        base_units = int(round(base_usdt * 1_000_000))
        for _ in range(120):
            units = base_units + (1 + secrets.randbelow(99)) * 1000
            if units not in used:
                return round(units / 1_000_000, 6), units
        units = base_units + 100_000
        while units in used:
            units += 1000
        return round(units / 1_000_000, 6), units

    async def get(self, order_id: str) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def get_by_authority(self, authority: str) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM orders WHERE authority=?", (authority,)
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def update_order(self, order_id: str, **fields) -> bool:
        clean = {k: v for k, v in fields.items() if k in _UPDATABLE_FIELDS}
        if not clean:
            return False
        if isinstance(clean.get("meta"), dict):
            clean["meta"] = json.dumps(clean["meta"], ensure_ascii=False)
        clean["updated_at"] = time.time()
        assignments = ", ".join(f"{key}=?" for key in clean)
        values = list(clean.values()) + [order_id]
        where = "order_id=?"
        if "status" in clean:
            # وضعیت سفارش پرداخت‌شده/لغوشده هرگز نباید با به‌روزرسانی معمولی برگردد.
            where += " AND status NOT IN ('paid', 'canceled')"
        db = await self._connect()
        try:
            cur = await db.execute(f"UPDATE orders SET {assignments} WHERE {where}", values)
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def mark_paid(
        self,
        order_id: str,
        *,
        ref_code: str | None = None,
        tx_hash: str | None = None,
    ) -> bool:
        now = time.time()
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE orders SET status='paid', paid_at=?, updated_at=?, "
                "ref_code=COALESCE(?, ref_code), tx_hash=COALESCE(?, tx_hash) "
                "WHERE order_id=? AND status NOT IN ('paid', 'canceled')",
                (now, now, ref_code, tx_hash, order_id),
            )
            await db.commit()
            changed = cur.rowcount == 1
        finally:
            await db.close()
        return changed

    async def set_status(self, order_id: str, status: str, **fields) -> bool:
        clean = {k: v for k, v in fields.items() if k in _UPDATABLE_FIELDS}
        clean["status"] = status
        if isinstance(clean.get("meta"), dict):
            clean["meta"] = json.dumps(clean["meta"], ensure_ascii=False)
        clean["updated_at"] = time.time()
        assignments = ", ".join(f"{key}=?" for key in clean)
        values = list(clean.values()) + [order_id]
        db = await self._connect()
        try:
            cur = await db.execute(
                f"UPDATE orders SET {assignments} WHERE order_id=? "
                "AND status NOT IN ('paid', 'canceled')",
                values,
            )
            await db.commit()
            changed = cur.rowcount == 1
        finally:
            await db.close()
        return changed

    async def cancel_order(self, order_id: str, user_id: int) -> bool:
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE orders SET status='canceled', updated_at=? WHERE order_id=? AND user_id=? "
                "AND status IN ('pending', 'awaiting_review', 'expired', 'failed')",
                (time.time(), order_id, int(user_id)),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def expire_orders(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE orders SET status='expired', updated_at=? "
                "WHERE status='pending' AND expires_at < ?",
                (now, now),
            )
            await db.commit()
            return int(cur.rowcount or 0)
        finally:
            await db.close()

    async def list_user_orders(self, user_id: int, limit: int = 10) -> list[dict]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
                (int(user_id), int(limit)),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def open_orders(self, method: str, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM orders WHERE method=? AND status IN "
                "('pending', 'awaiting_review', 'expired') AND created_at >= ? "
                "ORDER BY created_at ASC",
                (method, now - _match_window_seconds(method)),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def list_recent(self, status: str | None = None, limit: int = 20) -> list[dict]:
        db = await self._connect()
        try:
            if status:
                async with db.execute(
                    "SELECT * FROM orders WHERE status=? ORDER BY created_at DESC LIMIT ?",
                    (status, int(limit)),
                ) as cur:
                    rows = await cur.fetchall()
            else:
                async with db.execute(
                    "SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (int(limit),)
                ) as cur:
                    rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def search(
        self, query: str, status: str | None = None, limit: int = 20
    ) -> list[dict]:
        """جست‌وجوی سفارش‌ها با شناسه، کاربر، بسته، روش یا کد پیگیری (پارامتری)."""
        text = (query or "").strip()
        limit = max(1, int(limit))
        conditions: list[str] = []
        params: list = []
        if text:
            like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(
                "(order_id LIKE ? ESCAPE '\\' OR package LIKE ? ESCAPE '\\' "
                "OR method LIKE ? ESCAPE '\\' OR track_code LIKE ? ESCAPE '\\' "
                "OR ref_code LIKE ? ESCAPE '\\' OR tx_hash LIKE ? ESCAPE '\\')"
            )
            params.extend([like] * 6)
            if text.lstrip("-").isdigit():
                try:
                    numeric_id = int(text)
                except ValueError:
                    numeric_id = None
                if numeric_id is not None:
                    conditions[-1] = "(" + conditions[-1] + " OR user_id = ?)"
                    params.append(numeric_id)
        if status:
            conditions.append("status = ?")
            params.append(status)
        where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        params.append(limit)
        db = await self._connect()
        try:
            async with db.execute(
                f"SELECT * FROM orders{where} ORDER BY created_at DESC LIMIT ?", params
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def revenue_stats(self, now: float | None = None) -> dict:
        """خلاصهٔ درآمد تومانی/USDT و سفارش‌های پرداخت‌شده/در انتظار برای پنل مدیریت."""
        now = time.time() if now is None else now
        today_start = (
            datetime.fromtimestamp(now)
            .astimezone()
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        week_start = now - 7 * 86400
        month_start = now - 30 * 86400
        paid_ts = "COALESCE(paid_at, updated_at, created_at)"
        db = await self._connect()
        try:
            async def _sum_since(start: float | None) -> tuple[int, int]:
                if start is None:
                    sql = (
                        "SELECT COALESCE(SUM(amount_toman), 0), COUNT(*) FROM orders "
                        "WHERE status='paid'"
                    )
                    args: tuple = ()
                else:
                    sql = (
                        "SELECT COALESCE(SUM(amount_toman), 0), COUNT(*) FROM orders "
                        f"WHERE status='paid' AND {paid_ts} >= ?"
                    )
                    args = (start,)
                async with db.execute(sql, args) as cur:
                    row = await cur.fetchone()
                return int(row[0] or 0), int(row[1] or 0)

            today_sum, paid_today = await _sum_since(today_start)
            week_sum, paid_7d = await _sum_since(week_start)
            month_sum, paid_30d = await _sum_since(month_start)
            async with db.execute(
                "SELECT COALESCE(SUM(amount_usdt), 0) FROM orders "
                f"WHERE status='paid' AND method='crypto' AND {paid_ts} >= ?",
                (month_start,),
            ) as cur:
                row = await cur.fetchone()
            usdt_30d = round(float(row[0] or 0), 6) if row else 0.0
            async with db.execute(
                "SELECT status, COUNT(*) FROM orders "
                "WHERE status IN ('pending', 'awaiting_review') GROUP BY status"
            ) as cur:
                status_rows = await cur.fetchall()
            counts = {str(r[0]): int(r[1] or 0) for r in status_rows}
            async with db.execute(
                "SELECT method, COUNT(*), COALESCE(SUM(amount_toman), 0), "
                "COALESCE(SUM(amount_usdt), 0) FROM orders "
                f"WHERE status='paid' AND {paid_ts} >= ? GROUP BY method",
                (month_start,),
            ) as cur:
                method_rows = await cur.fetchall()
            by_method_30d = {
                str(r[0]): {
                    "count": int(r[1] or 0),
                    "toman": int(r[2] or 0),
                    "usdt": round(float(r[3] or 0), 6),
                }
                for r in method_rows
            }
            async with db.execute(
                "SELECT package, COUNT(*), COALESCE(SUM(amount_toman), 0) FROM orders "
                f"WHERE status='paid' AND {paid_ts} >= ? GROUP BY package",
                (month_start,),
            ) as cur:
                package_rows = await cur.fetchall()
            by_package_30d = {
                str(r[0]): {"count": int(r[1] or 0), "toman": int(r[2] or 0)}
                for r in package_rows
            }
        finally:
            await db.close()
        return {
            "today": today_sum,
            "revenue_7d": week_sum,
            "revenue_30d": month_sum,
            "paid_today": paid_today,
            "paid_7d": paid_7d,
            "paid_30d": paid_30d,
            "usdt_30d": usdt_30d,
            "pending": counts.get("pending", 0),
            "awaiting_review": counts.get("awaiting_review", 0),
            "by_method_30d": by_method_30d,
            "by_package_30d": by_package_30d,
        }

    async def paid_user_ids(self) -> list[int]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT DISTINCT user_id FROM orders WHERE status='paid' ORDER BY user_id"
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [int(r[0]) for r in rows]

    async def paid_counts_by_user(self) -> dict[int, int]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT user_id, COUNT(*) FROM orders WHERE status='paid' GROUP BY user_id"
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return {int(r[0]): int(r[1] or 0) for r in rows}

    async def find_card_order(self, amount_toman: int, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM orders WHERE method='card' AND amount_toman=? "
                "AND status IN ('pending', 'awaiting_review', 'expired') AND created_at >= ? "
                "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'awaiting_review' THEN 1 ELSE 2 END, "
                "created_at DESC LIMIT 1",
                (int(amount_toman), now - _match_window_seconds("card")),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def find_crypto_order(self, usdt_units: int, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM orders WHERE method='crypto' AND usdt_units=? "
                "AND status IN ('pending', 'awaiting_review', 'expired') AND created_at >= ? "
                "ORDER BY created_at DESC LIMIT 1",
                (int(usdt_units), now - _match_window_seconds("crypto")),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def claim_message(self, source: str, dedupe_key: str, body: str) -> bool:
        """Insert a dedupe key atomically; True only for the first time we see it."""
        db = await self._connect()
        try:
            cur = await db.execute(
                "INSERT OR IGNORE INTO seen_messages (source, dedupe_key, body, received_at) "
                "VALUES (?,?,?,?)",
                (source, dedupe_key, body[:1500], time.time()),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def set_message_order(self, source: str, dedupe_key: str, order_id: str | None) -> None:
        db = await self._connect()
        try:
            await db.execute(
                "UPDATE seen_messages SET matched_order=? WHERE source=? AND dedupe_key=?",
                (order_id, source, dedupe_key),
            )
            await db.commit()
        finally:
            await db.close()

    async def release_message(self, source: str, dedupe_key: str) -> None:
        """Release a claimed dedupe key so a failed attempt can be retried."""
        db = await self._connect()
        try:
            await db.execute(
                "DELETE FROM seen_messages WHERE source=? AND dedupe_key=? "
                "AND matched_order IS NULL",
                (source, dedupe_key),
            )
            await db.commit()
        finally:
            await db.close()

    async def prune_seen_messages(self, max_age_seconds: int = 35 * 86400) -> int:
        cutoff = time.time() - max(0, int(max_age_seconds))
        db = await self._connect()
        try:
            cur = await db.execute(
                "DELETE FROM seen_messages WHERE received_at < ?", (cutoff,)
            )
            await db.commit()
            return int(cur.rowcount or 0)
        finally:
            await db.close()

    async def paid_summary(self, user_id: int) -> tuple[int, int]:
        """(paid_count, paid_total_toman) for one user via SQL aggregate."""
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount_toman), 0) FROM orders "
                "WHERE user_id=? AND status='paid'",
                (int(user_id),),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        if not row:
            return 0, 0
        return int(row[0] or 0), int(row[1] or 0)


# ---------------------------------------------------------------- amounts & parsers


def format_card_number(number: str | None) -> str:
    digits = re.sub(r"\D", "", number or "")
    if len(digits) == 16:
        return "-".join(digits[i : i + 4] for i in range(0, 16, 4))
    return number or ""


def format_toman(amount: int | float | str) -> str:
    try:
        value = int(round(float(amount)))
    except (TypeError, ValueError):
        return str(amount)
    return f"{value:,}".replace(",", "٬").translate(_ASCII_TO_FA)


def format_usdt(amount: float) -> str:
    value = f"{float(amount):.3f}".rstrip("0").rstrip(".")
    if "." not in value:
        value += ".000"
    else:
        whole, _, frac = value.partition(".")
        value = f"{whole}.{frac.ljust(3, '0')}"
    return value.translate(_ASCII_TO_FA)


def parse_card_sms(text: str) -> dict | None:
    """Parse a Persian bank deposit/card-to-card SMS.

    Returns ``{"amount_toman", "tracking", "card_last4", "raw"}`` or ``None`` when the
    message is not an incoming deposit we can verify.
    """
    raw = _to_ascii_digits((text or "").strip())
    if len(raw) < 8:
        return None
    lowered = raw.lower()
    outgoing = ("برداشت", "کسر", "خرید از", "پرداخت از حساب", "انتقال از حساب", "شما پرداخت")
    if any(marker in raw for marker in outgoing):
        return None
    incoming = (
        "واریز",
        "به حساب",
        "به کارت",
        "کارت به کارت",
        "افزایش موجودی",
        "بستانکار",
        "دریافت",
        "deposit",
        "credited",
    )
    if not any(marker in lowered or marker in raw for marker in incoming):
        return None
    if "خرید" in raw and "واریز" not in raw and "کارت به کارت" not in raw:
        return None

    amount_patterns = (
        r"(?:مبلغ|به\s*مبلغ|واریز(?:ی)?|افزایش\s*موجودی)\s*[:：]?\s*([0-9][0-9,٬\.\s]{0,18})\s*(ریال|تومان|ت)",
        r"([0-9][0-9,٬\.]{2,})\s*(ریال|تومان)",
    )
    amount_toman: int | None = None
    for pattern in amount_patterns:
        for match in re.finditer(pattern, raw):
            value = _clean_int(match.group(1))
            if value is None or value <= 0:
                continue
            unit = match.group(2)
            if unit == "ریال":
                value = value // 10 if value % 10 == 0 else int(round(value / 10))
            if 100 <= value <= 100_000_000:
                amount_toman = value
                break
        if amount_toman is not None:
            break
    if amount_toman is None:
        return None

    tracking = ""
    tracking_patterns = (
        r"(?:کد\s*)?پیگیری\s*[:：]?\s*([A-Za-z0-9]{4,})",
        r"(?:شماره\s*)?سند\s*[:：]?\s*([A-Za-z0-9]{4,})",
        r"(?:شناسه\s*)?(?:پرداخت|تراکنش)\s*[:：]?\s*([A-Za-z0-9]{4,})",
        r"(?:شماره\s*)?مرجع\s*[:：]?\s*([A-Za-z0-9]{4,})",
        r"\bref(?:erence)?\s*[:：]?\s*([A-Za-z0-9]{4,})",
    )
    for pattern in tracking_patterns:
        match = re.search(pattern, raw, re.IGNORECASE)
        if match:
            tracking = match.group(1)
            break

    card_last4 = ""
    masked = re.findall(r"\b\d{4,6}[*•xX]{2,}(\d{4})\b", raw)
    if masked:
        card_last4 = masked[-1]
    else:
        for pattern in (
            r"(?:به\s*کارت|کارت\s*مقصد|مقصد|به\s*حساب)\s*[:：]?\s*([0-9*•xX]{4,20})",
            r"(?:انتهای|آخرین\s*ارقام)\s*کارت\s*[:：]?\s*(\d{4})",
        ):
            match = re.search(pattern, raw)
            if match:
                digits = re.sub(r"\D", "", match.group(1))
                if len(digits) >= 4:
                    card_last4 = digits[-4:]
                    break

    return {
        "amount_toman": int(amount_toman),
        "tracking": tracking,
        "card_last4": card_last4,
        "raw": raw[:600],
    }


def sms_dedupe_key(text: str) -> str:
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- gateway clients


class OnlineGatewayError(Exception):
    """خطای درگاه پرداخت آنلاین با پیام قابل نمایش."""


async def _http_post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    import httpx

    merged = {"Accept": "application/json", **(headers or {})}
    async with httpx.AsyncClient(timeout=12.0, headers=merged) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise OnlineGatewayError("پاسخ نامعتبر از درگاه پرداخت دریافت شد.") from exc
        if not isinstance(data, dict):
            raise OnlineGatewayError("پاسخ نامعتبر از درگاه پرداخت دریافت شد.")
        return data


async def _http_get_json(
    url: str, params: dict | None = None, headers: dict | None = None
) -> dict:
    import httpx

    merged = {"Accept": "application/json", **(headers or {})}
    async with httpx.AsyncClient(timeout=12.0, headers=merged) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()


class OnlineGateway:
    """Thin client for ZarinPal v4 or Zibal v1 (request + verify)."""

    def __init__(
        self,
        provider: str,
        merchant_id: str,
        callback_url: str,
        *,
        sandbox: bool = False,
    ) -> None:
        self.provider = (provider or "").strip().lower()
        self.merchant_id = merchant_id
        self.callback_url = callback_url
        self.sandbox = sandbox

    @property
    def base_url(self) -> str:
        if self.provider == "zarinpal":
            return "https://sandbox.zarinpal.com" if self.sandbox else "https://payment.zarinpal.com"
        return "https://gateway.zibal.ir"

    async def request(self, *, order_id: str, amount_toman: int, description: str) -> tuple[str, str]:
        if self.provider == "zarinpal":
            payload = {
                "merchant_id": self.merchant_id,
                "amount": int(amount_toman),
                "currency": "IRT",
                "description": description,
                "callback_url": self.callback_url,
                "metadata": {"order_id": order_id},
            }
            data = await _http_post_json(f"{self.base_url}/pg/v4/payment/request.json", payload)
            info = data.get("data")
            if not isinstance(info, dict) or not info.get("authority"):
                error = data.get("errors")
                message = ""
                if isinstance(error, dict):
                    message = str(error.get("message") or "")
                raise OnlineGatewayError(message or "درخواست درگاه زرین‌پال ناموفق بود.")
            code = info.get("code")
            if code is not None:
                try:
                    code_int = int(code)
                except (TypeError, ValueError):
                    code_int = -1
                if code_int != 100:
                    raise OnlineGatewayError(
                        str(info.get("message") or "درخواست درگاه زرین‌پال ناموفق بود.")
                    )
            authority = str(info["authority"])
            return f"{self.base_url}/pg/StartPay/{authority}", authority

        if self.provider == "zibal":
            payload = {
                "merchant": self.merchant_id,
                "amount": int(amount_toman) * 10,
                "callbackUrl": self.callback_url,
                "orderId": order_id,
                "description": description,
            }
            data = await _http_post_json(f"{self.base_url}/v1/request", payload)
            try:
                result = int(data.get("result", -1))
            except (TypeError, ValueError):
                result = -1
            if result != 100 or not data.get("trackId"):
                raise OnlineGatewayError(str(data.get("message") or "درخواست درگاه زیبال ناموفق بود."))
            track_id = str(data["trackId"])
            return f"{self.base_url}/start/{track_id}", track_id

        raise OnlineGatewayError("درگاه پرداخت پشتیبانی نمی‌شود.")

    async def verify(
        self, *, order_id: str, amount_toman: int, authority: str
    ) -> tuple[bool, str, str]:
        """Returns ``(ok, ref_code, message)``."""
        if self.provider == "zarinpal":
            payload = {
                "merchant_id": self.merchant_id,
                "amount": int(amount_toman),
                "authority": authority,
            }
            data = await _http_post_json(f"{self.base_url}/pg/v4/payment/verify.json", payload)
            info = data.get("data")
            if isinstance(info, dict):
                try:
                    code = int(info.get("code", -1))
                except (TypeError, ValueError):
                    code = -1
                if code in (100, 101):
                    return True, str(info.get("ref_id") or ""), "پرداخت تأیید شد."
            error = data.get("errors")
            message = ""
            if isinstance(error, dict):
                message = str(error.get("message") or "")
            if str(error).strip() == "[]":
                message = ""
            return False, "", message or "پرداخت تأیید نشد."

        if self.provider == "zibal":
            payload = {"merchant": self.merchant_id, "trackId": authority}
            data = await _http_post_json(f"{self.base_url}/v1/verify", payload)
            try:
                result = int(data.get("result", -1))
            except (TypeError, ValueError):
                result = -1
            if result in (100, 201, 202):
                ref = str(data.get("refNumber") or data.get("cardNumber") or "")
                return True, ref, "پرداخت تأیید شد."
            return False, "", str(data.get("message") or "پرداخت تأیید نشد.")

        return False, "", "درگاه پرداخت پشتیبانی نمی‌شود."


def gateway_from_settings(settings) -> OnlineGateway | None:
    p = getattr(settings, "payments", None)
    if p is None or not p.online_ready:
        return None
    return OnlineGateway(
        p.online_provider or "",
        p.online_merchant_id or "",
        p.online_callback_url or "",
        sandbox=p.online_sandbox,
    )


# ---------------------------------------------------------------- settlement helpers


def order_meta(order: dict | None) -> dict:
    """Parse the JSON ``meta`` column of an order safely."""
    raw = (order or {}).get("meta")
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def release_order_promo(growth, order_id: str) -> bool:
    """Release a reserved discount code for an order (cancel/failure/expiry)."""
    if growth is None or not order_id:
        return False
    try:
        return bool(await growth.release_redemption(order_id))
    except Exception as exc:
        logger.warning("promo release failed for %s: %s", order_id, exc)
        return False


async def confirm_order_promo(growth, order: dict) -> bool:
    """Confirm the discount redemption attached to a settled order (idempotent)."""
    if growth is None:
        return False
    meta = order_meta(order)
    code = meta.get("promo_code")
    if not code:
        return False
    try:
        return bool(
            await growth.confirm_redemption(str(code), int(order["user_id"]), order["order_id"])
        )
    except Exception as exc:
        logger.warning("promo confirm failed for %s: %s", order.get("order_id"), exc)
        return False


async def expire_pending_orders(deps) -> int:
    """Expire stale pending orders and release their expired discount reservations."""
    store = getattr(deps, "payments", None)
    if store is None:
        return 0
    expired = await store.expire_orders()
    growth = getattr(deps, "growth", None)
    if growth is not None:
        try:
            await growth.release_expired_reservations()
        except Exception as exc:
            logger.warning("promo reservation expiry sweep failed: %s", exc)
    try:
        await store.prune_seen_messages()
    except Exception as exc:
        logger.warning("seen_messages prune failed: %s", exc)
    return expired


async def settle_order(
    store: PaymentStore,
    credits,
    order: dict,
    *,
    ref_code: str | None = None,
    tx_hash: str | None = None,
    growth=None,
) -> dict:
    """Idempotently mark an open order paid and credit its package exactly once.

    Order row is marked paid first (atomic compare-and-set), then credits are granted
    idempotently by ``order:<id>`` reason. If the process crashes between the two, the
    next settle attempt heals the credit via the already-paid branch and never credits twice.
    """
    order_id = order["order_id"]
    user_id = int(order["user_id"])
    if credits is None:
        return {"ok": False, "credited": False, "balance": 0, "message": "سامانهٔ اعتبار آماده نیست."}
    reason = f"order:{order_id}"
    fresh = await store.get(order_id) or order
    status = fresh.get("status")
    if status == "paid":
        balance, healed = await credits.add_payment_once(user_id, int(fresh["credits"]), reason)
        await confirm_order_promo(growth, fresh)
        return {
            "ok": True,
            "credited": bool(healed),
            "already": True,
            "balance": balance,
            "order": await store.get(order_id) or fresh,
        }
    if status == "canceled":
        balance = await credits.balance(user_id)
        return {
            "ok": False,
            "credited": False,
            "balance": balance,
            "message": "این سفارش لغو شده است.",
            "order": fresh,
        }
    paid_now = await store.mark_paid(order_id, ref_code=ref_code, tx_hash=tx_hash)
    updated = await store.get(order_id) or fresh
    if not paid_now:
        if updated.get("status") == "paid":
            # مسابقهٔ هم‌زمان یا تلاش تکراری: اعتبار را idempotent تضمین/ترمیم کن
            balance, healed = await credits.add_payment_once(
                user_id, int(updated["credits"]), reason
            )
            await confirm_order_promo(growth, updated)
            return {
                "ok": True,
                "credited": bool(healed),
                "already": True,
                "balance": balance,
                "order": await store.get(order_id) or updated,
            }
        balance = await credits.balance(user_id)
        return {
            "ok": False,
            "credited": False,
            "balance": balance,
            "message": "این سفارش لغو شده است.",
            "order": updated,
        }
    balance, credited = await credits.add_payment_once(user_id, int(updated["credits"]), reason)
    await confirm_order_promo(growth, updated)
    return {
        "ok": True,
        "credited": bool(credited),
        "already": False,
        "balance": balance,
        "order": updated,
    }


async def notify_order_paid(bot, order: dict, result: dict) -> None:
    if bot is None:
        return
    credits = order.get("credits", 0)
    balance = result.get("balance", 0)
    text = (
        "✅ پرداخت تأیید شد!\n"
        f"{_fa_num(credits)} اعتبار به حسابت اضافه شد.\n"
        f"⭐ موجودی: {_fa_num(balance)}"
    )
    chat_id = int(order.get("chat_id") or order["user_id"])
    try:
        await bot.send_message(chat_id, text)
    except Exception as exc:
        logger.warning("payment notify failed for %s: %s", order.get("order_id"), exc)


async def verify_online_order(deps, order: dict) -> dict:
    store = getattr(deps, "payments", None)
    if store is None:
        return {"ok": False, "message": "سامانهٔ پرداخت آماده نیست."}
    fresh = await store.get(order["order_id"]) or order
    if fresh.get("status") == "paid":
        balance = 0
        healed = False
        if deps.credits is not None:
            balance, healed = await deps.credits.add_payment_once(
                int(fresh["user_id"]), int(fresh.get("credits") or 0), f"order:{fresh['order_id']}"
            )
        await confirm_order_promo(getattr(deps, "growth", None), fresh)
        return {
            "ok": True,
            "already": True,
            "credited": bool(healed),
            "balance": balance,
            "order": await store.get(fresh["order_id"]) or fresh,
        }
    if fresh.get("status") == "canceled":
        return {"ok": False, "message": "این سفارش لغو شده است.", "order": fresh}
    gateway = gateway_from_settings(deps.settings)
    if gateway is None:
        return {"ok": False, "message": "درگاه آنلاین فعال نیست.", "order": fresh}
    authority = fresh.get("authority")
    if not authority:
        return {"ok": False, "message": "کد پیگیری درگاه پیدا نشد؛ سفارش تازه بساز.", "order": fresh}
    try:
        ok, ref_code, message = await gateway.verify(
            order_id=fresh["order_id"],
            amount_toman=int(fresh.get("amount_toman") or 0),
            authority=str(authority),
        )
    except Exception as exc:
        logger.warning("online verify failed: %s", exc)
        return {
            "ok": False,
            "message": "ارتباط با درگاه برقرار نشد؛ کمی بعد دوباره بررسی کن.",
            "order": fresh,
        }
    if not ok:
        return {"ok": False, "message": message or "پرداخت تأیید نشد.", "order": fresh}
    result = await settle_order(
        store,
        getattr(deps, "credits", None),
        fresh,
        ref_code=ref_code or None,
        growth=getattr(deps, "growth", None),
    )
    result["order"] = await store.get(fresh["order_id"]) or fresh
    return result


def _param(params: dict, *names: str) -> str:
    lowered = {str(k).lower(): v for k, v in (params or {}).items()}
    for name in names:
        key = name.lower()
        if key in lowered and lowered[key] is not None:
            return str(lowered[key])
    return ""


async def handle_online_callback(deps, params: dict) -> dict:
    """Resolve a gateway redirect (ZarinPal Authority/Status or Zibal trackId/success)."""
    store = getattr(deps, "payments", None)
    if store is None:
        return {"ok": False, "message": "سامانهٔ پرداخت آماده نیست."}
    authority = _param(params, "Authority", "authority", "trackId", "trackid")
    order_id = _param(params, "order_id", "orderId", "order")
    order = None
    if authority:
        # اگر Authority ارائه شده، فقط با همان سفارش را پیدا کن؛ هرگز با order_id
        # به سفارش دیگری که به این Authority وصل نیست سقوط نکن.
        order = await store.get_by_authority(authority)
        if order is None:
            return {"ok": False, "message": "سفارش پرداخت پیدا نشد."}
        if order_id and order_id != order["order_id"]:
            return {"ok": False, "message": "سفارش پرداخت پیدا نشد."}
    elif order_id:
        order = await store.get(order_id)
    if order is None:
        return {"ok": False, "message": "سفارش پرداخت پیدا نشد."}

    if order.get("status") == "paid":
        # سفارش قبلاً پرداخت شده؛ کال‌بک تکراری/ناموفق نباید آن را «لغو شده» نشان دهد.
        return await verify_online_order(deps, order)
    provider = (order.get("provider") or (getattr(deps.settings.payments, "online_provider", "") or "")).lower()
    failed = False
    if provider == "zarinpal":
        status = _param(params, "Status", "status").strip().upper()
        failed = bool(status and status != "OK")
    elif provider == "zibal":
        success = _param(params, "success", "status").strip()
        failed = success in ("0", "false", "False", "NOK")
    if failed:
        changed = await store.set_status(order["order_id"], "failed")
        if not changed:
            # ممکن است هم‌زمان پرداخت تأیید شده باشد؛ هرگز سفارش پرداخت‌شده را ناموفق/آزادشده اعلام نکن.
            fresh = await store.get(order["order_id"]) or order
            if fresh.get("status") == "paid":
                return await verify_online_order(deps, fresh)
            return {"ok": False, "order": fresh, "message": "پرداخت در درگاه لغو شد."}
        await release_order_promo(getattr(deps, "growth", None), order["order_id"])
        return {"ok": False, "order": order, "message": "پرداخت در درگاه لغو شد."}

    return await verify_online_order(deps, order)


# ---------------------------------------------------------------- card SMS / IMAP


async def process_card_sms(
    deps,
    bot,
    raw_text: str,
    *,
    source: str = "card_sms",
    dedupe_key: str | None = None,
) -> dict:
    store = getattr(deps, "payments", None)
    if store is None:
        return {"ok": False, "reason": "store_unavailable"}
    info = parse_card_sms(raw_text)
    if not info:
        return {"ok": False, "reason": "unparsed"}
    expected_digits = re.sub(r"\D", "", getattr(deps.settings.payments, "card_number", None) or "")
    expected_last4 = expected_digits[-4:] if len(expected_digits) >= 4 else ""
    if info.get("card_last4") and expected_last4 and info["card_last4"] != expected_last4:
        return {"ok": False, "reason": "wrong_card", "card_last4": info["card_last4"]}
    key = dedupe_key or sms_dedupe_key(raw_text)
    claimed = await store.claim_message(source, key, raw_text)
    if not claimed:
        return {"ok": True, "duplicate": True}
    try:
        order = await store.find_card_order(info["amount_toman"])
        if order is None:
            await store.release_message(source, key)
            logger.info(
                "card sms unmatched amount=%s tracking=%s",
                info["amount_toman"],
                info.get("tracking") or "-",
            )
            return {
                "ok": True,
                "matched": False,
                "amount_toman": info["amount_toman"],
            }
        result = await settle_order(
            store,
            getattr(deps, "credits", None),
            order,
            ref_code=info.get("tracking") or None,
            growth=getattr(deps, "growth", None),
        )
        if not result.get("ok"):
            await store.release_message(source, key)
            return {
                "ok": False,
                "matched": False,
                "order_id": order["order_id"],
                "reason": "order_not_payable",
                "balance": result.get("balance", 0),
            }
        await store.set_message_order(source, key, order["order_id"])
    except Exception:
        await store.release_message(source, key)
        raise
    if result.get("credited"):
        await notify_order_paid(bot, order, result)
    return {
        "ok": True,
        "matched": True,
        "order_id": order["order_id"],
        "credited": bool(result.get("credited")),
        "balance": result.get("balance", 0),
    }


def verify_webhook_secret(settings, provided: str | None) -> bool:
    expected = getattr(settings.payments, "card_webhook_secret", None) or ""
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(provided), str(expected))


def _decode_email_body(msg) -> str:
    body = ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            content = part.get_content()
            if part.get_content_type() == "text/html":
                content = re.sub(r"<[^>]+>", " ", str(content))
                content = html.unescape(content)
            body = str(content or "")
    except Exception:
        body = ""
    if not body:
        try:
            if msg.is_multipart():
                parts = []
                for chunk in msg.walk():
                    if chunk.get_content_type() in ("text/plain", "text/html"):
                        payload = chunk.get_payload(decode=True) or b""
                        charset = chunk.get_content_charset() or "utf-8"
                        try:
                            parts.append(payload.decode(charset, errors="replace"))
                        except LookupError:
                            parts.append(payload.decode("utf-8", errors="replace"))
                body = "\n".join(parts)
            else:
                payload = msg.get_payload(decode=True) or b""
                charset = msg.get_content_charset() or "utf-8"
                try:
                    body = payload.decode(charset, errors="replace")
                except LookupError:
                    body = payload.decode("utf-8", errors="replace")
        except Exception:
            body = ""
    return body


def _fetch_imap_messages(p: PaymentsSettings) -> list[dict]:
    """Fetch unseen messages via IMAP without changing flags (marked later)."""
    if p.imap_ssl:
        mail = imaplib.IMAP4_SSL(p.imap_host or "", int(p.imap_port or 993), timeout=15)
    else:
        mail = imaplib.IMAP4(p.imap_host or "", int(p.imap_port or 143), timeout=15)
    try:
        mail.login(p.imap_user or "", p.imap_password or "")
        mail.select(p.imap_mailbox or "INBOX")
        typ, data = mail.search(None, p.imap_search or "UNSEEN")
        if typ != "OK" or not data or not data[0]:
            return []
        ids = [item.decode("ascii", "ignore") for item in data[0].split()][-50:]
        messages: list[dict] = []
        for msg_id in ids:
            typ, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")
            if typ != "OK":
                continue
            raw = b""
            for item in msg_data or []:
                if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                    raw = bytes(item[1])
                    break
            if not raw:
                continue
            parsed = email.message_from_bytes(raw, policy=policy.default)
            subject = str(parsed.get("Subject") or "")
            sender = str(parsed.get("From") or "")
            message_id = str(parsed.get("Message-ID") or "")
            skip = False
            if p.imap_sender_filter:
                skip = p.imap_sender_filter.lower() not in sender.lower()
            body = "" if skip else _decode_email_body(parsed)
            messages.append(
                {
                    "id": msg_id,
                    "message_id": message_id,
                    "subject": subject,
                    "sender": sender,
                    "body": body,
                    "skip": skip,
                }
            )
        return messages
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def _mark_imap_seen(p: PaymentsSettings, ids: list[str]) -> None:
    if not ids:
        return
    if p.imap_ssl:
        mail = imaplib.IMAP4_SSL(p.imap_host or "", int(p.imap_port or 993), timeout=15)
    else:
        mail = imaplib.IMAP4(p.imap_host or "", int(p.imap_port or 143), timeout=15)
    try:
        mail.login(p.imap_user or "", p.imap_password or "")
        mail.select(p.imap_mailbox or "INBOX")
        for msg_id in ids:
            try:
                mail.store(str(msg_id), "+FLAGS", "\\Seen")
            except Exception:
                pass
    finally:
        try:
            mail.logout()
        except Exception:
            pass


async def poll_card_imap(deps, bot) -> list[dict]:
    p = deps.settings.payments
    if not (p.card_ready and p.card_imap_ready) or getattr(deps, "payments", None) is None:
        return []
    try:
        messages = await asyncio.to_thread(_fetch_imap_messages, p)
    except Exception as exc:
        logger.warning("payment imap fetch failed: %s", exc)
        return []
    if not messages:
        return []
    results: list[dict] = []
    seen_ids: list[str] = []
    for msg in messages:
        if msg.get("skip"):
            if msg.get("id"):
                seen_ids.append(str(msg["id"]))
            continue
        text = f"{msg.get('subject', '')}\n{msg.get('body', '')}".strip()
        if not text:
            if msg.get("id"):
                seen_ids.append(str(msg["id"]))
            continue
        dedupe = msg.get("message_id") or sms_dedupe_key(text)
        try:
            result = await process_card_sms(deps, bot, text, source="card_sms", dedupe_key=dedupe)
        except Exception as exc:
            logger.warning("card sms processing failed: %s", exc)
            result = {"ok": False, "reason": "error"}
            results.append(result)
            continue  # پیام را Seen نمی‌کنیم تا در دور بعد دوباره تلاش شود
        results.append(result)
        if result.get("ok") is False and result.get("reason") in ("error", "store_unavailable"):
            continue  # خطای موقت؛ پیام را Seen نمی‌کنیم تا در دور بعد دوباره تلاش شود
        if msg.get("id"):
            seen_ids.append(str(msg["id"]))
    if seen_ids:
        try:
            await asyncio.to_thread(_mark_imap_seen, p, seen_ids)
        except Exception as exc:
            logger.warning("payment imap mark-seen failed: %s", exc)
    return results


# ---------------------------------------------------------------- USDT-TRC20 monitoring


async def fetch_trc20_transfers(
    address: str,
    api_key: str | None = None,
    min_timestamp_ms: int = 0,
    limit: int = 50,
) -> list[dict]:
    """Fetch incoming USDT-TRC20 transfers, following TronGrid fingerprints up to 20 pages."""
    url = TRONGRID_TRC20_URL.format(address=address)
    params: dict[str, str] = {
        "only_to": "true",
        "limit": str(limit),
        "contract_address": TRC20_USDT_CONTRACT,
        "min_timestamp": str(max(0, int(min_timestamp_ms))),
    }
    headers = {"TRON-PRO-API-KEY": api_key} if api_key else {}
    transfers: list[dict] = []
    seen_fingerprints: set[str] = set()
    for _ in range(20):
        data = await _http_get_json(url, params=params, headers=headers)
        if isinstance(data, dict):
            items = data.get("data")
            meta = data.get("meta") or {}
        else:
            items = data
            meta = {}
        for item in items or []:
            if not isinstance(item, dict):
                continue
            token_info = item.get("token_info")
            if not isinstance(token_info, dict):
                token_info = {}
            try:
                value = int(str(item.get("value") or "0"))
            except (TypeError, ValueError):
                continue
            try:
                decimals = int(token_info.get("decimals") or 6)
            except (TypeError, ValueError):
                decimals = 6
            try:
                timestamp = int(item.get("block_timestamp") or 0)
            except (TypeError, ValueError):
                timestamp = 0
            transfers.append(
                {
                    "tx_id": str(item.get("transaction_id") or ""),
                    "from": str(item.get("from") or ""),
                    "to": str(item.get("to") or ""),
                    "value": value,
                    "token": str(token_info.get("address") or ""),
                    "decimals": decimals,
                    "timestamp": timestamp,
                }
            )
        fingerprint = str(meta.get("fingerprint") or "") if isinstance(meta, dict) else ""
        if not fingerprint or fingerprint in seen_fingerprints or not items:
            break
        seen_fingerprints.add(fingerprint)
        params = {**params, "fingerprint": fingerprint}
    return transfers


async def poll_crypto(deps, bot) -> list[dict]:
    p = deps.settings.payments
    store = getattr(deps, "payments", None)
    if store is None or not p.crypto_ready:
        return []
    open_orders = await store.open_orders("crypto")
    if not open_orders:
        return []
    min_ts = int(min(float(order["created_at"]) for order in open_orders) * 1000) - 60_000
    try:
        transfers = await fetch_trc20_transfers(
            p.crypto_trc20_address or "", p.crypto_api_key, min_ts
        )
    except Exception as exc:
        logger.warning("crypto poll failed: %s", exc)
        return []
    expected_address = str(p.crypto_trc20_address or "")
    results: list[dict] = []
    for tx in sorted(transfers, key=lambda item: item.get("timestamp", 0)):
        # تطابق دقیق مقصد و قرارداد؛ فیلد خالی هرگز نباید به‌عنوان منطبق پذیرفته شود.
        if str(tx.get("to") or "") != expected_address:
            continue
        if str(tx.get("token") or "") != TRC20_USDT_CONTRACT:
            continue
        try:
            value = int(tx.get("value") or 0)
        except (TypeError, ValueError):
            continue
        tx_id = str(tx.get("tx_id") or "")
        if not tx_id or value <= 0:
            continue
        key = f"{tx_id}:{value}"
        claimed = await store.claim_message(
            "crypto", key, f"{tx_id} value={value} from={tx.get('from', '')}"
        )
        if not claimed:
            continue
        try:
            order = await store.find_crypto_order(value)
            if order is None:
                await store.release_message("crypto", key)
                results.append({"ok": True, "matched": False, "tx_id": tx_id, "value": value})
                continue
            settle = await settle_order(
                store,
                getattr(deps, "credits", None),
                order,
                ref_code=tx_id,
                tx_hash=tx_id,
                growth=getattr(deps, "growth", None),
            )
            if not settle.get("ok"):
                await store.release_message("crypto", key)
                results.append(
                    {"ok": False, "matched": False, "tx_id": tx_id, "reason": "order_not_payable"}
                )
                continue
            await store.set_message_order("crypto", key, order["order_id"])
        except Exception as exc:
            logger.warning("crypto tx processing failed for %s: %s", tx_id, exc)
            try:
                await store.release_message("crypto", key)
            except Exception:
                pass
            results.append({"ok": False, "matched": False, "tx_id": tx_id, "reason": "error"})
            continue
        if settle.get("credited"):
            await notify_order_paid(bot, order, settle)
        results.append(
            {
                "ok": True,
                "matched": True,
                "order_id": order["order_id"],
                "credited": bool(settle.get("credited")),
                "balance": settle.get("balance", 0),
            }
        )
    return results


async def payments_loop(deps, bot) -> None:
    """Background loop: expire orders, poll IMAP for bank SMS and TronGrid for USDT."""
    store = getattr(deps, "payments", None)
    if store is None:
        return
    last_imap = 0.0
    last_crypto = 0.0
    last_expire = 0.0
    while True:
        now = time.monotonic()
        try:
            if now - last_expire >= 60:
                last_expire = now
                await expire_pending_orders(deps)
            p = deps.settings.payments
            if (
                p.card_ready
                and p.card_imap_ready
                and now - last_imap >= max(3, int(p.imap_poll_interval or 10))
            ):
                last_imap = now
                await poll_card_imap(deps, bot)
            if (
                p.crypto_ready
                and now - last_crypto >= max(5, int(p.crypto_poll_interval or 15))
            ):
                last_crypto = now
                await poll_crypto(deps, bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("payments loop error: %s", exc)
        await asyncio.sleep(2.0)
