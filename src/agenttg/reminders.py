"""Persistent reminders: SQLite store + due scheduler."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import aiosqlite
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)


def reminders_db_path(settings) -> Path:
    return Path(settings.db.sqlite_path).parent / "reminders.db"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    next_run_at_utc REAL NOT NULL,
    recurrence TEXT NOT NULL DEFAULT 'once',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (enabled, next_run_at_utc);
"""


@dataclass
class Reminder:
    id: int
    user_id: int
    chat_id: int
    text: str
    next_run_at_utc: float
    recurrence: str
    enabled: bool


def _row(row) -> Reminder:
    return Reminder(row[0], row[1], row[2], row[3], row[4], row[5], bool(row[6]))


class ReminderStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db = str(db_path)

    async def setup(self) -> None:
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=10000")
            await db.executescript(_SCHEMA)
            await db.commit()

    async def add(self, user_id: int, chat_id: int, text: str, next_run_at_utc: float, recurrence: str = "once") -> int:
        if recurrence not in ("once", "daily", "weekly"):
            raise ValueError("recurrence نامعتبر")
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute(
                "INSERT INTO reminders (user_id, chat_id, text, next_run_at_utc, recurrence, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, chat_id, text, next_run_at_utc, recurrence, time.time()),
            )
            await db.commit()
            return cur.lastrowid

    async def due(self, now: float) -> list[Reminder]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT id,user_id,chat_id,text,next_run_at_utc,recurrence,enabled FROM reminders WHERE enabled=1 AND next_run_at_utc<=? ORDER BY next_run_at_utc",
                (now,),
            ) as cur:
                return [_row(r) for r in await cur.fetchall()]

    async def list_for_user(self, user_id: int) -> list[Reminder]:
        async with aiosqlite.connect(self._db) as db:
            async with db.execute(
                "SELECT id,user_id,chat_id,text,next_run_at_utc,recurrence,enabled FROM reminders WHERE user_id=? ORDER BY next_run_at_utc",
                (user_id,),
            ) as cur:
                return [_row(r) for r in await cur.fetchall()]

    async def mark_fired(self, reminder: Reminder) -> None:
        async with aiosqlite.connect(self._db) as db:
            if reminder.recurrence == "once":
                await db.execute("UPDATE reminders SET enabled=0 WHERE id=?", (reminder.id,))
            else:
                delta = 86400 if reminder.recurrence == "daily" else 604800
                next_run = max(time.time(), reminder.next_run_at_utc) + delta
                await db.execute(
                    "UPDATE reminders SET next_run_at_utc=? WHERE id=?",
                    (next_run, reminder.id),
                )
            await db.commit()

    async def cancel(self, reminder_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute(
                "UPDATE reminders SET enabled=0 WHERE id=? AND user_id=?",
                (reminder_id, user_id),
            )
            await db.commit()
            return cur.rowcount == 1

    async def delete_all(self, user_id: int) -> int:
        """حذف کامل همهٔ یادآورهای یک کاربر (فعال و غیرفعال)."""
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute("DELETE FROM reminders WHERE user_id=?", (user_id,))
            await db.commit()
            return int(cur.rowcount or 0)

    async def prune(self, days: int = 30) -> int:
        cutoff = time.time() - days * 86400
        async with aiosqlite.connect(self._db) as db:
            cur = await db.execute(
                "DELETE FROM reminders WHERE enabled=0 AND next_run_at_utc < ?",
                (cutoff,),
            )
            await db.commit()
            return cur.rowcount


class ReminderScheduler:
    def __init__(self, store: ReminderStore, bot) -> None:
        self._store = store
        self._bot = bot

    async def tick(self, now: float | None = None) -> int:
        now = now or time.time()
        sent = 0
        for reminder in await self._store.due(now):
            try:
                await self._bot.send_message(
                    reminder.chat_id,
                    f"⏰ یادآوری: {reminder.text}",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")]]
                    ),
                )
                await self._store.mark_fired(reminder)
                sent += 1
            except Exception as exc:
                logger.warning("reminder %s send failed: %s", reminder.id, exc)
        return sent


async def reminder_scheduler_loop(store: ReminderStore, bot, interval: float = 30) -> None:
    scheduler = ReminderScheduler(store, bot)
    while True:
        try:
            await scheduler.tick()
        except Exception as exc:
            # One DB/network hiccup must not kill the scheduler forever.
            logger.exception("reminder scheduler tick failed: %s", exc)
        await asyncio.sleep(interval)
