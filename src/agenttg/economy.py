"""Credits and Telegram Stars packages (commercial metering)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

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
"""


class CreditStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def balance(self, user_id: int) -> int:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT credits FROM balances WHERE user_id=?", (user_id,)) as cur:
                row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def add(self, user_id: int, amount: int, reason: str) -> int:
        async with aiosqlite.connect(self._db) as db:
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
        return await self.balance(user_id)

    async def add_payment_once(self, user_id: int, amount: int, reason: str) -> tuple[int, bool]:
        """ثبت پرداخت فقط یک‌بار بر اساس reason یکتا (مثلاً charge_id تلگرام).

        خروجی: (موجودی جدید، آیا همین حالا اعتبار اضافه شد؟)
        """
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA busy_timeout=10000")
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT 1 FROM ledger WHERE reason=? LIMIT 1", (reason,)
                ) as cur:
                    exists = await cur.fetchone() is not None
                if exists:
                    await db.rollback()
                    return await self.balance(user_id), False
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
        return await self.balance(user_id), True

    async def spend(self, user_id: int, amount: int, reason: str) -> bool:
        if amount <= 0:
            return True
        async with aiosqlite.connect(self._db) as db:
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
        return True

    async def ensure_welcome(self, user_id: int) -> int:
        """Give a one-time trial to new users (no ledger rows => never seen)."""
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT COUNT(*) FROM ledger WHERE user_id=?", (user_id,)) as cur:
                count = (await cur.fetchone())[0]
        if count:
            return await self.balance(user_id)
        return await self.add(user_id, WELCOME_CREDITS, "welcome")

    async def history(self, user_id: int, limit: int = 10) -> list[dict]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT delta, reason, ts FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ) as cur:
                rows = await cur.fetchall()
        return [{"delta": r[0], "reason": r[1], "ts": r[2]} for r in rows]

    async def referral_count(self, user_id: int) -> int:
        """تعداد کاربرانی که تا حالا با لینک دعوت این کاربر وارد شده‌اند."""
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM ledger WHERE user_id=? AND reason LIKE 'referral:%'",
                (int(user_id),),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0

    async def total_credits(self) -> int:
        """مجموع اعتبار در گردش برای پنل مدیریت."""
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT COALESCE(SUM(credits), 0) FROM balances") as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0

    async def list_balances(self, limit: int = 20) -> list[dict]:
        """فهرست موجودی کاربران برای پنل مدیریت (بیشترین موجودی اول)."""
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT user_id, credits FROM balances ORDER BY credits DESC, user_id LIMIT ?",
                (int(limit),),
            ) as cur:
                rows = await cur.fetchall()
        return [{"user_id": r[0], "credits": int(r[1])} for r in rows]

    async def balance_user_ids(self) -> set[int]:
        """همهٔ کاربرانی که ردیف حساب اعتبار دارند (بدون سقف)."""
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT user_id FROM balances") as cur:
                rows = await cur.fetchall()
        return {int(r[0]) for r in rows}

    async def ledger_user_ids(self, prefix: str = "") -> set[int]:
        """کاربرانی که ردیفی با پیشوند مشخص در ledger دارند (مثلاً stars:)."""
        async with aiosqlite.connect(self._db) as db:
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
        async with aiosqlite.connect(self._db) as db:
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
        async with aiosqlite.connect(self._db) as db:
            async with db.execute("SELECT DISTINCT user_id FROM ledger WHERE delta < 0") as cur:
                rows = await cur.fetchall()
        return {int(r[0]) for r in rows}

    async def stars_purchase_count(self, days: int = 30, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cutoff = now - max(0, int(days)) * 86400
        async with aiosqlite.connect(self._db) as db:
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
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE substr(reason, 1, 6) = 'stars:' "
                "AND delta > 0 AND ts >= ?",
                (cutoff,),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0
