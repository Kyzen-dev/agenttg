"""Promo/gift codes, redemptions, and broadcast history in ``growth.db``."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

import aiosqlite

from agenttg.economy import PACKAGES

logger = logging.getLogger(__name__)
CODE_RE = re.compile(r"^[A-Z0-9_-]{3,24}$")
# رزرو هدیه باید عمر محدود داشته باشد تا خطای پاک‌سازی فاز ۲ برای همیشه سقف کد را قفل نکند.
GIFT_RESERVATION_TTL_SECONDS = 15 * 60
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS promo_codes (
    code TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    value INTEGER NOT NULL,
    discount_type TEXT,
    max_uses INTEGER NOT NULL DEFAULT 0,
    used_count INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    expires_at REAL,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS code_redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'reserved',
    order_id TEXT,
    credits INTEGER,
    expires_at REAL,
    created_at REAL NOT NULL,
    used_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_redemptions_order
    ON code_redemptions (order_id) WHERE order_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_redemptions_user_code
    ON code_redemptions (code, user_id) WHERE status IN ('reserved', 'used');
CREATE INDEX IF NOT EXISTS idx_redemptions_code_status
    ON code_redemptions (code, status, expires_at);
CREATE TABLE IF NOT EXISTS broadcasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id INTEGER NOT NULL,
    segment TEXT NOT NULL,
    text TEXT NOT NULL,
    recipients_count INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS expired_redemptions (
    order_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    expired_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_expired_redemptions_time
    ON expired_redemptions (expired_at);
"""


def _fa(value) -> str:
    return str(value).translate(_FA_DIGITS)


def normalize_code(code: str | None) -> str:
    return (code or "").strip().upper()


def discount_amounts(package_key: str, code_row: dict) -> tuple[int, float]:
    """Return discounted ``(toman, usdt)`` for a package and a discount code row."""
    if not code_row or code_row.get("kind") != "discount":
        raise ValueError("کد تخفیف معتبر نیست.")
    base = PACKAGES[package_key]
    base_toman = int(base["toman"])
    base_usdt = float(base["usdt"])
    value = int(code_row.get("value") or 0)
    discount_type = code_row.get("discount_type")
    if discount_type == "percent":
        factor = max(0.0, min(100.0, 100.0 - value)) / 100.0
        toman = max(1000, int(round(base_toman * factor)))
        usdt = max(0.001, round(base_usdt * factor, 3))
    elif discount_type == "fixed":
        toman = max(1000, base_toman - value)
        ratio = (toman / base_toman) if base_toman > 0 else 0.0
        usdt = max(0.001, round(base_usdt * ratio, 3))
    else:
        raise ValueError("نوع تخفیف معتبر نیست.")
    return toman, usdt


class GrowthStore:
    """SQLite store for promo/gift codes, atomic redemptions, and broadcasts."""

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

    async def _sweep_expired_reserved(self, db: aiosqlite.Connection, now: float) -> int:
        """Move expired order-linked reservations to a late-confirm ledger before deleting.

        Gift reservations have no order id; they are deleted and recovered idempotently
        through the credit ledger (``gift:<code>:<user>``) on the next attempt.
        """
        await db.execute(
            "INSERT OR REPLACE INTO expired_redemptions "
            "(order_id, code, user_id, kind, expired_at) "
            "SELECT order_id, code, user_id, kind, ? FROM code_redemptions "
            "WHERE status='reserved' AND order_id IS NOT NULL "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (now, now),
        )
        cur = await db.execute(
            "DELETE FROM code_redemptions WHERE status='reserved' "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        )
        return int(cur.rowcount or 0)

    # ------------------------------------------------------------ admin CRUD

    async def create_code(
        self,
        code: str,
        *,
        kind: str,
        value: int,
        discount_type: str | None = None,
        max_uses: int = 0,
        expires_days: int = 0,
        created_by: int | None = None,
        now: float | None = None,
    ) -> tuple[bool, str]:
        clean = normalize_code(code)
        if not CODE_RE.fullmatch(clean):
            return False, "کد باید ۳ تا ۲۴ کاراکتر انگلیسی/عدد/خط تیره باشد."
        if kind not in ("gift", "discount"):
            return False, "نوع کد نامعتبر است."
        try:
            value = int(value)
            max_uses = int(max_uses)
            expires_days = int(expires_days)
        except (TypeError, ValueError):
            return False, "مقدار واردشده معتبر نیست."
        if max_uses < 0:
            return False, "سقف استفاده نمی‌تواند منفی باشد."
        if expires_days < 0 or expires_days > 365:
            return False, "مدت اعتبار باید بین ۰ تا ۳۶۵ روز باشد."
        if kind == "gift":
            if not (1 <= value <= 1000):
                return False, "تعداد اعتبار کد هدیه باید بین ۱ تا ۱۰۰۰ باشد."
            discount_type = None
        else:
            if discount_type == "percent":
                if not (1 <= value <= 90):
                    return False, "درصد تخفیف باید بین ۱ تا ۹۰ باشد."
            elif discount_type == "fixed":
                if not (1_000 <= value <= 10_000_000):
                    return False, "مبلغ تخفیف باید بین ۱٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ تومان باشد."
            else:
                return False, "نوع تخفیف باید درصدی یا مبلغی باشد."
        now = time.time() if now is None else now
        expires_at = now + expires_days * 86400 if expires_days > 0 else None
        db = await self._connect()
        try:
            async with db.execute("SELECT 1 FROM promo_codes WHERE code=?", (clean,)) as cur:
                if await cur.fetchone() is not None:
                    return False, "این کد قبلاً ساخته شده است."
            try:
                await db.execute(
                    "INSERT INTO promo_codes (code, kind, value, discount_type, max_uses, "
                    "used_count, active, expires_at, created_by, created_at) "
                    "VALUES (?,?,?,?,?,0,1,?,?,?)",
                    (clean, kind, value, discount_type, max_uses, expires_at, created_by, now),
                )
                await db.commit()
            except aiosqlite.IntegrityError:
                return False, "این کد قبلاً ساخته شده است."
        finally:
            await db.close()
        return True, f"✅ کد {clean} ساخته شد."

    async def get_code(self, code: str) -> dict | None:
        clean = normalize_code(code)
        db = await self._connect()
        try:
            async with db.execute("SELECT * FROM promo_codes WHERE code=?", (clean,)) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def list_codes(self, limit: int = 20) -> list[dict]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM promo_codes ORDER BY created_at DESC, code DESC LIMIT ?",
                (max(1, int(limit)),),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def set_active(self, code: str, active: bool) -> bool:
        clean = normalize_code(code)
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE promo_codes SET active=? WHERE code=?",
                (1 if active else 0, clean),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def count_active_codes(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT COUNT(*) FROM promo_codes WHERE active=1 "
                "AND (expires_at IS NULL OR expires_at > ?) "
                "AND (max_uses = 0 OR used_count < max_uses)",
                (now,),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return int(row[0] or 0) if row else 0

    # ------------------------------------------------------------ discount flow

    async def _discount_problem(
        self, db: aiosqlite.Connection, clean: str, user_id: int, now: float
    ) -> tuple[str | None, aiosqlite.Row | None]:
        async with db.execute("SELECT * FROM promo_codes WHERE code=?", (clean,)) as cur:
            row = await cur.fetchone()
        if row is None:
            return "کد تخفیف پیدا نشد.", None
        if row["kind"] != "discount":
            return "این کد، کد تخفیف نیست.", row
        if not row["active"]:
            return "این کد غیرفعال است.", row
        if row["expires_at"] is not None and float(row["expires_at"]) <= now:
            return "این کد منقضی شده است.", row
        async with db.execute(
            "SELECT 1 FROM code_redemptions WHERE code=? AND user_id=? "
            "AND (status='used' OR (status='reserved' AND "
            "(expires_at IS NULL OR expires_at > ?))) LIMIT 1",
            (clean, int(user_id), now),
        ) as cur:
            if await cur.fetchone() is not None:
                return "شما قبلاً از این کد استفاده کرده‌اید.", row
        if int(row["max_uses"] or 0) > 0:
            # used_count already counts used rows; add only active reservations
            async with db.execute(
                "SELECT COUNT(*) FROM code_redemptions WHERE code=? AND status='reserved' "
                "AND (expires_at IS NULL OR expires_at > ?)",
                (clean, now),
            ) as cur:
                reserved_row = await cur.fetchone()
            total = int(row["used_count"] or 0) + int(
                (reserved_row[0] if reserved_row else 0) or 0
            )
            if total >= int(row["max_uses"] or 0):
                return "سقف استفاده از این کد پر شده است.", row
        return None, row

    async def check_discount(
        self, code: str, user_id: int, now: float | None = None
    ) -> tuple[bool, str | dict]:
        now = time.time() if now is None else now
        clean = normalize_code(code)
        db = await self._connect()
        try:
            problem, row = await self._discount_problem(db, clean, int(user_id), now)
        finally:
            await db.close()
        if problem:
            return False, problem
        assert row is not None
        return True, dict(row)

    async def reserve_discount(
        self,
        code: str,
        user_id: int,
        order_id: str,
        expires_at: float,
        now: float | None = None,
    ) -> tuple[bool, str]:
        now = time.time() if now is None else now
        clean = normalize_code(code)
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await self._sweep_expired_reserved(db, now)
                async with db.execute(
                    "SELECT 1 FROM code_redemptions WHERE order_id=? LIMIT 1", (order_id,)
                ) as cur:
                    if await cur.fetchone() is not None:
                        await db.rollback()
                        return False, "این سفارش قبلاً برای کد تخفیف ثبت شده است."
                problem, row = await self._discount_problem(db, clean, int(user_id), now)
                if problem:
                    await db.rollback()
                    return False, problem
                assert row is not None
                await db.execute(
                    "INSERT INTO code_redemptions (code, user_id, kind, status, order_id, "
                    "expires_at, created_at) VALUES (?,?, 'discount', 'reserved', ?,?,?)",
                    (clean, int(user_id), order_id, float(expires_at), now),
                )
                await db.commit()
                return True, "کد تخفیف اعمال شد."
            except Exception:
                await db.rollback()
                raise
        finally:
            await db.close()

    async def confirm_redemption(
        self,
        code: str,
        user_id: int,
        order_id: str,
        now: float | None = None,
    ) -> bool:
        now = time.time() if now is None else now
        clean = normalize_code(code)
        uid = int(user_id)
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT id, code, user_id, status FROM code_redemptions WHERE order_id=?",
                    (order_id,),
                ) as cur:
                    existing = await cur.fetchone()
                if existing is not None and existing["status"] == "used":
                    same = existing["code"] == clean and int(existing["user_id"]) == uid
                    if same:
                        await db.commit()
                        return True
                    await db.rollback()
                    return False
                async with db.execute(
                    "SELECT id FROM code_redemptions WHERE code=? AND user_id=? "
                    "AND order_id=? AND status='reserved'",
                    (clean, uid, order_id),
                ) as cur:
                    reserved = await cur.fetchone()
                if reserved is None:
                    # رزرو با انقضای سفارش پاک شده اما پرداخت دیر رسیده است
                    async with db.execute(
                        "SELECT 1 FROM expired_redemptions "
                        "WHERE order_id=? AND code=? AND user_id=?",
                        (order_id, clean, uid),
                    ) as cur:
                        late = await cur.fetchone() is not None
                    if not late:
                        await db.rollback()
                        return False
                    async with db.execute(
                        "SELECT 1 FROM code_redemptions WHERE code=? AND user_id=? "
                        "AND status IN ('reserved', 'used') LIMIT 1",
                        (clean, uid),
                    ) as cur:
                        already_used = await cur.fetchone() is not None
                    if already_used:
                        await db.execute(
                            "DELETE FROM expired_redemptions WHERE order_id=?", (order_id,)
                        )
                        await db.commit()
                        return True
                    try:
                        await db.execute(
                            "INSERT INTO code_redemptions (code, user_id, kind, status, "
                            "order_id, created_at, used_at) "
                            "VALUES (?,?,'discount','used',?,?,?)",
                            (clean, uid, order_id, now, now),
                        )
                    except aiosqlite.IntegrityError:
                        await db.rollback()
                        return True
                    await db.execute(
                        "UPDATE promo_codes SET used_count = used_count + 1 "
                        "WHERE code=? AND (max_uses=0 OR used_count < max_uses)",
                        (clean,),
                    )
                    await db.execute(
                        "DELETE FROM expired_redemptions WHERE order_id=?", (order_id,)
                    )
                    await db.commit()
                    return True
                await db.execute(
                    "UPDATE code_redemptions SET status='used', used_at=? WHERE id=?",
                    (now, int(reserved["id"])),
                )
                await db.execute(
                    "UPDATE promo_codes SET used_count = used_count + 1 "
                    "WHERE code=? AND (max_uses=0 OR used_count < max_uses)",
                    (clean,),
                )
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise
        finally:
            await db.close()

    async def release_redemption(self, order_id: str) -> bool:
        db = await self._connect()
        try:
            cur = await db.execute(
                "DELETE FROM code_redemptions WHERE order_id=? AND status='reserved'",
                (order_id,),
            )
            await db.commit()
            return cur.rowcount > 0
        finally:
            await db.close()

    async def release_expired_reservations(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                released = await self._sweep_expired_reserved(db, now)
                await db.execute(
                    "DELETE FROM expired_redemptions WHERE expired_at < ?",
                    (now - 30 * 86400,),
                )
                await db.commit()
                return released
            except Exception:
                await db.rollback()
                raise
        finally:
            await db.close()

    # ------------------------------------------------------------ gift flow

    async def redeem_gift(
        self,
        code: str,
        user_id: int,
        credits_store,
        now: float | None = None,
    ) -> tuple[bool, str]:
        now = time.time() if now is None else now
        clean = normalize_code(code)
        uid = int(user_id)
        redemption_id: int | None = None
        value = 0
        grant_reason = f"gift:{clean}:{uid}"
        already_granted = False
        has_grant = getattr(credits_store, "has_grant", None)
        if callable(has_grant):
            try:
                already_granted = bool(await has_grant(uid, grant_reason))
            except Exception as exc:
                logger.debug("gift grant lookup failed for %s/%s: %s", clean, uid, exc)
        # فاز ۱: اعتبارسنجی و رزرو (یا بازیابی رزرو نیمه‌کارهٔ تلاش قبلی)
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await self._sweep_expired_reserved(db, now)
                async with db.execute(
                    "SELECT * FROM promo_codes WHERE code=?", (clean,)
                ) as cur:
                    row = await cur.fetchone()
                if row is None:
                    await db.rollback()
                    return False, "کد هدیه پیدا نشد."
                if row["kind"] != "gift":
                    await db.rollback()
                    return False, "این کد تخفیف است؛ هنگام خرید از /buy روی «کد تخفیف» بزن."
                if not row["active"]:
                    await db.rollback()
                    return False, "این کد غیرفعال است."
                if row["expires_at"] is not None and float(row["expires_at"]) <= now:
                    await db.rollback()
                    return False, "این کد منقضی شده است."
                async with db.execute(
                    "SELECT id, status, credits, expires_at FROM code_redemptions "
                    "WHERE code=? AND user_id=? AND kind='gift' "
                    "AND status IN ('reserved', 'used') LIMIT 1",
                    (clean, uid),
                ) as cur:
                    existing = await cur.fetchone()
                if existing is not None:
                    if existing["status"] == "used":
                        await db.rollback()
                        return False, "شما قبلاً از این کد هدیه استفاده کرده‌اید."
                    redemption_id = int(existing["id"])
                    value = int(existing["credits"] or row["value"])
                    if existing["expires_at"] is None:
                        await db.execute(
                            "UPDATE code_redemptions SET expires_at=? WHERE id=?",
                            (now + GIFT_RESERVATION_TTL_SECONDS, redemption_id),
                        )
                    await db.commit()
                else:
                    if int(row["max_uses"] or 0) > 0 and not already_granted:
                        async with db.execute(
                            "SELECT COUNT(*) FROM code_redemptions WHERE code=? "
                            "AND status='reserved'",
                            (clean,),
                        ) as cur:
                            reserved_count = int((await cur.fetchone())[0] or 0)
                        if int(row["used_count"] or 0) + reserved_count >= int(
                            row["max_uses"] or 0
                        ):
                            await db.rollback()
                            return False, "سقف استفاده از این کد پر شده است."
                    value = int(row["value"])
                    try:
                        cur = await db.execute(
                            "INSERT INTO code_redemptions (code, user_id, kind, status, credits, "
                            "expires_at, created_at) VALUES (?,?,'gift','reserved',?,?,?)",
                            (clean, uid, value, now + GIFT_RESERVATION_TTL_SECONDS, now),
                        )
                    except aiosqlite.IntegrityError:
                        await db.rollback()
                        return False, "شما قبلاً از این کد هدیه استفاده کرده‌اید."
                    redemption_id = int(cur.lastrowid)
                    await db.commit()
            except Exception:
                await db.rollback()
                raise
        finally:
            await db.close()

        # فاز ۲: افزودن اعتبار به‌صورت idempotent (reason یکتا per-user/code)
        try:
            if credits_store is None:
                raise RuntimeError("credit store unavailable")
            balance, _credited = await credits_store.add_payment_once(
                uid, value, grant_reason
            )
        except Exception:
            # رزرو را آزاد کن؛ تلاش بعدی بدون افزایش دوبارهٔ اعتبار کامل می‌شود
            db = await self._connect()
            try:
                await db.execute(
                    "DELETE FROM code_redemptions WHERE id=? AND status='reserved'",
                    (redemption_id,),
                )
                await db.commit()
            except Exception:
                await db.rollback()
            finally:
                await db.close()
            return False, "افزودن اعتبار ناموفق بود؛ کمی بعد دوباره تلاش کن."

        # فاز ۳: نهایی‌سازی used و شمارنده (فقط یک‌بار و هرگز فراتر از سقف)
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute(
                    "UPDATE code_redemptions SET status='used', used_at=? "
                    "WHERE id=? AND status='reserved'",
                    (now, redemption_id),
                )
                if cur.rowcount == 1:
                    await db.execute(
                        "UPDATE promo_codes SET used_count = used_count + 1 "
                        "WHERE code=? AND (max_uses=0 OR used_count < max_uses)",
                        (clean,),
                    )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        except Exception as exc:
            logger.warning("gift finalize failed for %s/%s: %s", clean, uid, exc)
            return False, "اعتبار اضافه شد ولی نهایی‌سازی کد ناموفق بود؛ دوباره تلاش کن."
        finally:
            await db.close()
        return True, f"🎁 {_fa(value)} اعتبار به حسابت اضافه شد. موجودی: {_fa(balance)}"

    # ------------------------------------------------------------ broadcasts

    async def record_broadcast(
        self,
        admin_id: int,
        segment: str,
        text: str,
        recipients_count: int,
        sent: int,
        failed: int,
    ) -> int:
        db = await self._connect()
        try:
            cur = await db.execute(
                "INSERT INTO broadcasts (admin_id, segment, text, recipients_count, sent, "
                "failed, created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    int(admin_id),
                    segment,
                    text,
                    int(recipients_count),
                    int(sent),
                    int(failed),
                    time.time(),
                ),
            )
            await db.commit()
            return int(cur.lastrowid)
        finally:
            await db.close()

    async def list_broadcasts(self, limit: int = 10) -> list[dict]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM broadcasts ORDER BY created_at DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]
