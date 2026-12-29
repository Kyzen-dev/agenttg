"""Per-user LLM usage tracking (tokens + estimated cost) and 7-day dashboard summaries."""
from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
from langchain_core.callbacks import BaseCallbackHandler

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost REAL NOT NULL DEFAULT 0,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage (ts);
CREATE INDEX IF NOT EXISTS idx_usage_user_ts ON usage (user_id, ts);
"""

# قیمت پیش‌فرض هر ۱ میلیون توکن [ورودی، خروجی] — قابل بازنویسی با config.models.pricing
DEFAULT_PRICING: dict[str, list[float]] = {
    "gpt-4o-mini": [0.15, 0.60],
    "gpt-4o": [2.50, 10.00],
    "claude-haiku": [0.25, 1.25],
    "gemini-2.0-flash": [0.10, 0.40],
}


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    pricing: dict | None = None,
) -> float:
    low = (model or "").lower()
    if "free" in low:
        return 0.0
    table = pricing if pricing is not None else DEFAULT_PRICING
    for key, rates in table.items():
        if key and key.lower() in low:
            try:
                inp, out = float(rates[0]), float(rates[1])
            except Exception:
                continue
            return round((input_tokens * inp + output_tokens * out) / 1_000_000, 8)
    return 0.0


class UsageStore:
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
            await db.commit()

    async def record(
        self,
        user_id: int,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost: float,
        ts: float | None = None,
    ) -> None:
        async with self._conn() as db:
            await db.execute(
                "INSERT INTO usage (user_id, model, input_tokens, output_tokens, cost, ts) "
                "VALUES (?,?,?,?,?,?)",
                (int(user_id or 0), model or "", int(input_tokens or 0), int(output_tokens or 0),
                 float(cost or 0), float(ts if ts is not None else time.time())),
            )
            await db.commit()

    def record_sync(
        self,
        user_id: int,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost: float,
        ts: float | None = None,
    ) -> None:
        """Thread-safe synchronous insert for LLM callbacks (which may run off the event loop)."""
        conn = sqlite3.connect(self._db, timeout=10)
        try:
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute(
                "INSERT INTO usage (user_id, model, input_tokens, output_tokens, cost, ts) "
                "VALUES (?,?,?,?,?,?)",
                (int(user_id or 0), model or "", int(input_tokens or 0), int(output_tokens or 0),
                 float(cost or 0), float(ts if ts is not None else time.time())),
            )
            conn.commit()
        finally:
            conn.close()

    async def prune(self, days: int = 90) -> int:
        cutoff = time.time() - days * 86400
        async with self._conn() as db:
            cur = await db.execute("DELETE FROM usage WHERE ts < ?", (cutoff,))
            await db.commit()
            return cur.rowcount

    async def delete_user(self, user_id: int) -> int:
        """حذف رکوردهای مصرف یک کاربر (برای حذف حساب/داده)."""
        async with self._conn() as db:
            cur = await db.execute("DELETE FROM usage WHERE user_id=?", (int(user_id),))
            await db.commit()
            return int(cur.rowcount or 0)

    async def summary(self, days: int = 7) -> dict:
        since = time.time() - days * 86400
        async with self._conn() as db:
            async with db.execute(
                "SELECT model, SUM(input_tokens), SUM(output_tokens), SUM(cost) FROM usage "
                "WHERE ts >= ? GROUP BY model ORDER BY SUM(cost) DESC, SUM(input_tokens + output_tokens) DESC",
                (since,),
            ) as cur:
                model_rows = await cur.fetchall()
            async with db.execute(
                "SELECT date(ts, 'unixepoch', 'localtime') AS day, "
                "SUM(input_tokens + output_tokens), SUM(cost) FROM usage "
                "WHERE ts >= ? GROUP BY day ORDER BY day",
                (since,),
            ) as cur:
                day_rows = await cur.fetchall()
        by_model = [
            {
                "model": r[0] or "",
                "input_tokens": int(r[1] or 0),
                "output_tokens": int(r[2] or 0),
                "tokens": int((r[1] or 0) + (r[2] or 0)),
                "cost": round(float(r[3] or 0), 6),
            }
            for r in model_rows
        ]
        daily = [
            {"day": r[0], "tokens": int(r[1] or 0), "cost": round(float(r[2] or 0), 6)}
            for r in day_rows
        ]
        total_in = sum(row["input_tokens"] for row in by_model)
        total_out = sum(row["output_tokens"] for row in by_model)
        total_cost = round(sum(row["cost"] for row in by_model), 6)
        return {
            "days": days,
            "total_input": total_in,
            "total_output": total_out,
            "total_tokens": total_in + total_out,
            "total_cost": total_cost,
            "by_model": by_model,
            "daily": daily,
        }


    async def user_summary(self, user_id: int, days: int = 7) -> dict:
        """مصرف یک کاربر در بازه: تعداد فراخوانی مدل، توکن و هزینهٔ تخمینی."""
        since = time.time() - days * 86400
        async with self._conn() as db:
            async with db.execute(
                "SELECT COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0), "
                "COALESCE(SUM(cost), 0), COUNT(*) FROM usage WHERE user_id=? AND ts>=?",
                (int(user_id), since),
            ) as cur:
                row = await cur.fetchone()
        inp, out, cost, calls = (int(row[0]), int(row[1]), float(row[2]), int(row[3])) if row else (0, 0, 0.0, 0)
        return {"input": inp, "output": out, "total": inp + out, "cost": round(cost, 6), "calls": calls}


def empty_summary(days: int = 7) -> dict:
    return {
        "days": days, "total_input": 0, "total_output": 0, "total_tokens": 0,
        "total_cost": 0.0, "by_model": [], "daily": [],
    }


def extract_usage(response) -> tuple[str, int, int]:
    llm_output = getattr(response, "llm_output", None) or {}
    usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
    model = llm_output.get("model_name") or llm_output.get("model") or ""
    if not usage:
        for generation_list in getattr(response, "generations", []) or []:
            for generation in generation_list or []:
                message = getattr(generation, "message", None)
                if message is None:
                    continue
                meta = getattr(message, "usage_metadata", None) or {}
                resp_meta = getattr(message, "response_metadata", None) or {}
                usage = meta or resp_meta.get("token_usage") or {}
                model = model or resp_meta.get("model_name") or resp_meta.get("model") or ""
                if usage:
                    break
            if usage:
                break
    if not isinstance(usage, dict):
        usage = {}
    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or 0)
    if total and not output_tokens and total >= input_tokens:
        output_tokens = total - input_tokens
    return str(model or "unknown"), input_tokens, output_tokens


class UsageCallback(BaseCallbackHandler):
    """Records token usage after each LLM call into UsageStore."""

    def __init__(self, store: UsageStore, user_id: int, pricing: dict | None = None) -> None:
        super().__init__()
        self._store = store
        self._user_id = int(user_id or 0)
        self._pricing = pricing

    def on_llm_end(self, response, **kwargs) -> None:
        try:
            model, input_tokens, output_tokens = extract_usage(response)
            if input_tokens == 0 and output_tokens == 0:
                return
            cost = estimate_cost(model, input_tokens, output_tokens, self._pricing)
            self._store.record_sync(self._user_id, model, input_tokens, output_tokens, cost)
        except Exception:
            logger.debug("usage record failed", exc_info=True)
