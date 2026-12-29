"""Credits and Telegram Stars packages (commercial metering)."""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

# قیمت‌ها: Stars (XTR)، تومان (برای کارت‌به‌کارت/درگاه) و USDT-TRC20.
PACKAGES = {
    "starter": {
        "stars": 50,
        "credits": 5,
        "title": "بستهٔ شروع",
        "desc": "۵ اعتبار برای تصویر/صدا",
        "toman": 49_000,
        "usdt": 1.0,
    },
    "plus": {
        "stars": 150,
        "credits": 20,
        "title": "بستهٔ حرفه‌ای",
        "desc": "۲۰ اعتبار",
        "toman": 149_000,
        "usdt": 3.0,
    },
    "pro": {
        "stars": 400,
        "credits": 60,
        "title": "بستهٔ حرفه‌ای پلاس",
        "desc": "۶۰ اعتبار",
        "toman": 399_000,
        "usdt": 8.0,
    },
}

COSTS = {"image": 1, "tts": 1, "stt": 1}
WELCOME_CREDITS = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS balances (
    user_id INTEGER PRIMARY KEY,
    credits INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_user ON ledger (user_id, id);
CREATE INDEX IF NOT EXISTS idx_ledger_reason ON ledger (reason);
"""

# ایندکس یکتای پرداخت‌ها/پاداش‌ها (per-user)؛ روی دیتابیس‌های قدیمی با رکورد تکراری
# ساخته نمی‌شود و تراکنش‌های BEGIN IMMEDIATE همچنان از پرداخت دوباره جلوگیری می‌کنند.
_UNIQUE_REASON_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_unique_grant ON ledger (user_id, reason) "
    "WHERE reason = 'welcome' OR reason GLOB 'order:*' OR reason GLOB 'stars:*' "
    "OR reason GLOB 'gift:*' OR reason GLOB 'referral:*'"
)


class CreditStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    @asynccontextmanager
    async def _conn(self):
        db = await aiosqlite.connect(self._db, timeout=10)
        try:
            await db.execute("PRAGMA busy_timeout=10000")
            yield db
        finally:
            await db.close()

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with self._conn() as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.executescript(_SCHEMA)
            try:
                await db.execute(_UNIQUE_REASON_SQL)
            except aiosqlite.IntegrityError as exc:
                logger.warning("legacy duplicate ledger rows; unique grant index skipped: %s", exc)
            await db.commit()

    async def _apply_grant(
        self, db: aiosqlite.Connection, user_id: int, amount: int, reason: str, now: float
    ) -> None:
        await db.execute(
            "INSERT INTO balances (user_id, credits) VALUES (?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET credits = credits + excluded.credits",
            (int(user_id), int(amount)),
        )
        await db.execute(
            "INSERT INTO ledger (user_id, delta, reason, ts) VALUES (?,?,?,?)",
            (int(user_id), int(amount), reason, now),
        )

    async def balance(self, user_id: int) -> int:
        async with self._conn() as db:
            async with db.execute("SELECT credits FROM balances WHERE user_id=?", (user_id,)) as cur:
                row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def add(self, user_id: int, amount: int, reason: str) -> int:
        async with self._conn() as db:
            try:
                await db.execute(
                    "INSERT INTO balances (user_id, credits) VALUES (?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET credits = credits + excluded.credits",
                    (user_id, amount),
                )
                await db.execute(
                    "INSERT INTO ledger (user_id, delta, reason, ts) VALUES (?,?,?,?)",
                    (user_id, amount, reason, time.time()),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.balance(user_id)

    async def has_grant(self, user_id: int, reason: str) -> bool:
        """آیا این grant یکتا قبلاً برای کاربر ثبت شده است؟ (برای بازیابی idempotent)."""
        async with self._conn() as db:
            async with db.execute(
                "SELECT 1 FROM ledger WHERE user_id=? AND reason=? LIMIT 1",
                (int(user_id), str(reason)),
            ) as cur:
                return await cur.fetchone() is not None

    async def add_payment_once(self, user_id: int, amount: int, reason: str) -> tuple[int, bool]:
        """ثبت پرداخت فقط یک‌بار برای هر (کاربر، reason یکتا) — مثلاً charge_id تلگرام.

        خروجی: (موجودی جدید، آیا همین حالا اعتبار اضافه شد؟)
        """
        uid = int(user_id)
        async with self._conn() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT 1 FROM ledger WHERE user_id=? AND reason=? LIMIT 1", (uid, reason)
                ) as cur:
                    exists = await cur.fetchone() is not None
                if exists:
                    await db.rollback()
                    return await self.balance(uid), False
                await self._apply_grant(db, uid, int(amount), reason, time.time())
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.balance(uid), True

    async def spend(self, user_id: int, amount: int, reason: str) -> bool:
        if amount <= 0:
            return True
        async with self._conn() as db:
            try:
                cur = await db.execute(
                    "UPDATE balances SET credits = credits - ? WHERE user_id=? AND credits >= ?",
                    (amount, user_id, amount),
                )
                if cur.rowcount != 1:
                    await db.rollback()
                    return False
                await db.execute(
                    "INSERT INTO ledger (user_id, delta, reason, ts) VALUES (?,?,?,?)",
                    (user_id, -amount, reason, time.time()),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return True

    async def start_user(self, user_id: int, referrer_id: int = 0) -> tuple[int, bool]:
        """Atomic /start grants: one-time welcome + one-time referral pair for brand-new users.

        Returns ``(balance, referral_granted)``.
        """
        uid = int(user_id)
        ref = int(referrer_id or 0)
        if ref <= 0 or ref == uid:
            ref = 0
        now = time.time()
        referral_granted = False
        async with self._conn() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT 1 FROM ledger WHERE user_id=? LIMIT 1", (uid,)
                ) as cur:
                    seen = await cur.fetchone() is not None
                if seen:
                    await db.rollback()
                else:
                    await self._apply_grant(db, uid, WELCOME_CREDITS, "welcome", now)
                    if ref:
                        await self._apply_grant(db, ref, 1, f"referral:{uid}", now)
                        await self._apply_grant(db, uid, 1, "referral_welcome", now)
                        referral_granted = True
                    await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.balance(uid), referral_granted

    async def ensure_welcome(self, user_id: int) -> int:
        """Give a one-time trial to new users (no ledger rows => never seen)."""
        balance, _ = await self.start_user(user_id)
        return balance

    async def history(self, user_id: int, limit: int = 10) -> list[dict]:
        async with self._conn() as db:
            async with db.execute(
                "SELECT delta, reason, ts FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ) as cur:
                rows = await cur.fetchall()
        return [{"delta": r[0], "reason": r[1], "ts": r[2]} for r in rows]

    async def referral_count(self, user_id: int) -> int:
        """تعداد کاربرانی که تا حالا با لینک دعوت این کاربر وارد شده‌اند."""
        async with self._conn() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM ledger WHERE user_id=? AND reason LIKE 'referral:%'",
                (int(user_id),),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0

    async def total_credits(self) -> int:
        """مجموع اعتبار در گردش برای پنل مدیریت."""
        async with self._conn() as db:
            async with db.execute("SELECT COALESCE(SUM(credits), 0) FROM balances") as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0

    async def list_balances(self, limit: int = 20) -> list[dict]:
        """فهرست موجودی کاربران برای پنل مدیریت (بیشترین موجودی اول)."""
        async with self._conn() as db:
            async with db.execute(
                "SELECT user_id, credits FROM balances ORDER BY credits DESC, user_id LIMIT ?",
                (int(limit),),
            ) as cur:
                rows = await cur.fetchall()
        return [{"user_id": r[0], "credits": int(r[1])} for r in rows]

    async def balance_user_ids(self) -> set[int]:
        """همهٔ کاربرانی که ردیف حساب اعتبار دارند (بدون سقف)."""
        async with self._conn() as db:
            async with db.execute("SELECT user_id FROM balances") as cur:
                rows = await cur.fetchall()
        return {int(r[0]) for r in rows}

    async def ledger_user_ids(self, prefix: str = "") -> set[int]:
        """کاربرانی که ردیفی با پیشوند مشخص در ledger دارند (مثلاً stars:)."""
        async with self._conn() as db:
            if prefix:
                async with db.execute(
                    "SELECT DISTINCT user_id FROM ledger WHERE substr(reason, 1, ?) = ?",
                    (len(prefix), prefix),
                ) as cur:
                    rows = await cur.fetchall()
            else:
                async with db.execute("SELECT DISTINCT user_id FROM ledger") as cur:
                    rows = await cur.fetchall()
        return {int(r[0]) for r in rows}

    async def ledger_counts_by_user(self, prefix: str = "") -> dict[int, int]:
        """تعداد ردیف‌های هر کاربر با پیشوند مشخص (برای خریداران مکرر)."""
        async with self._conn() as db:
            if prefix:
                async with db.execute(
                    "SELECT user_id, COUNT(*) FROM ledger WHERE substr(reason, 1, ?) = ? "
                    "GROUP BY user_id",
                    (len(prefix), prefix),
                ) as cur:
                    rows = await cur.fetchall()
            else:
                async with db.execute(
                    "SELECT user_id, COUNT(*) FROM ledger GROUP BY user_id"
                ) as cur:
                    rows = await cur.fetchall()
        return {int(r[0]): int(r[1] or 0) for r in rows}

    async def users_with_debits(self) -> set[int]:
        """کاربرانی که حداقل یک مصرف/کسر اعتبار (delta منفی) داشته‌اند."""
        async with self._conn() as db:
            async with db.execute("SELECT DISTINCT user_id FROM ledger WHERE delta < 0") as cur:
                rows = await cur.fetchall()
        return {int(r[0]) for r in rows}

    async def stars_purchase_count(self, days: int = 30, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cutoff = now - max(0, int(days)) * 86400
        async with self._conn() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM ledger WHERE substr(reason, 1, 6) = 'stars:' "
                "AND delta > 0 AND ts >= ?",
                (cutoff,),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0

    async def stars_purchase_credits(self, days: int = 30, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cutoff = now - max(0, int(days)) * 86400
        async with self._conn() as db:
            async with db.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE substr(reason, 1, 6) = 'stars:' "
                "AND delta > 0 AND ts >= ?",
                (cutoff,),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0
