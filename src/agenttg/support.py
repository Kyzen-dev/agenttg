"""Support ticket persistence in ``support.db`` (SQLite, WAL, busy_timeout)."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

VALID_STATUSES = ("open", "pending", "closed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_tickets_user_status ON tickets (user_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_status_updated ON tickets (status, updated_at DESC);
CREATE TABLE IF NOT EXISTS ticket_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    sender TEXT NOT NULL,
    sender_id INTEGER,
    body TEXT NOT NULL,
    ts REAL NOT NULL,
    telegram_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket ON ticket_messages (ticket_id, id);
CREATE INDEX IF NOT EXISTS idx_ticket_messages_tg ON ticket_messages (sender, telegram_message_id);
"""


class SupportStore:
    """SQLite-backed support inbox: tickets, messages, statuses, and reply lookup."""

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

    async def get_ticket(self, ticket_id: int) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute("SELECT * FROM tickets WHERE id=?", (int(ticket_id),)) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def get_active_ticket(self, user_id: int) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM tickets WHERE user_id=? AND status IN ('open', 'pending') "
                "ORDER BY updated_at DESC, id DESC LIMIT 1",
                (int(user_id),),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def create_ticket(self, user_id: int, body: str) -> dict:
        now = time.time()
        text = (body or "").strip()
        db = await self._connect()
        try:
            cur = await db.execute(
                "INSERT INTO tickets (user_id, status, created_at, updated_at, closed_at) "
                "VALUES (?, 'open', ?, ?, NULL)",
                (int(user_id), now, now),
            )
            ticket_id = int(cur.lastrowid)
            await db.execute(
                "INSERT INTO ticket_messages (ticket_id, sender, sender_id, body, ts) "
                "VALUES (?, 'user', ?, ?, ?)",
                (ticket_id, int(user_id), text, now),
            )
            await db.commit()
        finally:
            await db.close()
        ticket = await self.get_ticket(ticket_id)
        assert ticket is not None
        return ticket

    async def append_user_message(self, ticket_id: int, body: str, reopen: bool = True) -> bool:
        now = time.time()
        text = (body or "").strip()
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT user_id FROM tickets WHERE id=?", (int(ticket_id),)
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                return False
            if reopen:
                await db.execute(
                    "UPDATE tickets SET status='open', closed_at=NULL, updated_at=? WHERE id=?",
                    (now, int(ticket_id)),
                )
            else:
                await db.execute(
                    "UPDATE tickets SET updated_at=? WHERE id=?", (now, int(ticket_id))
                )
            await db.execute(
                "INSERT INTO ticket_messages (ticket_id, sender, sender_id, body, ts) "
                "VALUES (?, 'user', ?, ?, ?)",
                (int(ticket_id), int(row["user_id"]), text, now),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    async def add_staff_message(
        self,
        ticket_id: int,
        staff_id: int,
        body: str,
        telegram_message_id: int | None = None,
    ) -> int | None:
        now = time.time()
        text = (body or "").strip()
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT id FROM tickets WHERE id=?", (int(ticket_id),)
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                return None
            cur = await db.execute(
                "INSERT INTO ticket_messages "
                "(ticket_id, sender, sender_id, body, ts, telegram_message_id) "
                "VALUES (?, 'staff', ?, ?, ?, ?)",
                (
                    int(ticket_id),
                    int(staff_id),
                    text,
                    now,
                    int(telegram_message_id) if telegram_message_id is not None else None,
                ),
            )
            message_id = int(cur.lastrowid)
            await db.execute(
                "UPDATE tickets SET status='pending', closed_at=NULL, updated_at=? WHERE id=?",
                (now, int(ticket_id)),
            )
            await db.commit()
            return message_id
        finally:
            await db.close()

    async def set_telegram_message_id(self, message_id: int, telegram_message_id: int) -> bool:
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE ticket_messages SET telegram_message_id=? WHERE id=?",
                (int(telegram_message_id), int(message_id)),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def delete_message(
        self,
        message_id: int,
        *,
        restore_status: str | None = None,
        restore_updated_at: float | None = None,
        restore_closed_at: float | None = None,
    ) -> bool:
        """حذف پیام ذخیره‌شده (برای rollback وقتی ارسال تلگرام شکست خورد)."""
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT ticket_id FROM ticket_messages WHERE id=?", (int(message_id),)
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                return False
            ticket_id = int(row["ticket_id"])
            cur = await db.execute(
                "DELETE FROM ticket_messages WHERE id=?", (int(message_id),)
            )
            if restore_status in VALID_STATUSES:
                await db.execute(
                    "UPDATE tickets SET status=?, updated_at=COALESCE(?, updated_at), "
                    "closed_at=? WHERE id=?",
                    (restore_status, restore_updated_at, restore_closed_at, ticket_id),
                )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def list_messages(self, ticket_id: int, limit: int = 20) -> list[dict]:
        limit = max(1, int(limit))
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT * FROM (SELECT * FROM ticket_messages WHERE ticket_id=? "
                "ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (int(ticket_id), limit),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def list_tickets(self, status: str | None = None, limit: int = 10) -> list[dict]:
        limit = max(1, int(limit))
        db = await self._connect()
        try:
            if status:
                async with db.execute(
                    "SELECT * FROM tickets WHERE status=? "
                    "ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END, "
                    "updated_at DESC, id DESC LIMIT ?",
                    (status, limit),
                ) as cur:
                    rows = await cur.fetchall()
            else:
                async with db.execute(
                    "SELECT * FROM tickets "
                    "ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END, "
                    "updated_at DESC, id DESC LIMIT ?",
                    (limit,),
                ) as cur:
                    rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def counts(self) -> dict:
        result = {"open": 0, "pending": 0, "closed": 0}
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT status, COUNT(*) FROM tickets GROUP BY status"
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        for row in rows:
            key = str(row[0])
            if key in result:
                result[key] = int(row[1] or 0)
        return result

    async def set_status(self, ticket_id: int, status: str) -> bool:
        if status not in VALID_STATUSES:
            return False
        now = time.time()
        closed_at = now if status == "closed" else None
        db = await self._connect()
        try:
            cur = await db.execute(
                "UPDATE tickets SET status=?, updated_at=?, "
                "closed_at=CASE WHEN ?='closed' THEN ? ELSE NULL END WHERE id=?",
                (status, now, status, closed_at, int(ticket_id)),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def find_ticket_for_bot_message(self, user_id: int, message_id: int) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT t.* FROM ticket_messages tm JOIN tickets t ON t.id = tm.ticket_id "
                "WHERE tm.sender='staff' AND tm.telegram_message_id=? AND t.user_id=? "
                "ORDER BY tm.id DESC LIMIT 1",
                (int(message_id), int(user_id)),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return dict(row) if row else None

    async def list_for_user(self, user_id: int, limit: int = 20) -> list[dict]:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT t.*, (SELECT body FROM ticket_messages m WHERE m.ticket_id=t.id "
                "ORDER BY m.id DESC LIMIT 1) AS last_message "
                "FROM tickets t WHERE t.user_id=? ORDER BY t.updated_at DESC, t.id DESC LIMIT ?",
                (int(user_id), max(1, int(limit))),
            ) as cur:
                rows = await cur.fetchall()
        finally:
            await db.close()
        return [dict(row) for row in rows]

    async def count_for_user(self, user_id: int) -> int:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT COUNT(*) FROM tickets WHERE user_id=?", (int(user_id),)
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return int(row[0] or 0) if row else 0

    async def delete_user(self, user_id: int) -> int:
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT id FROM tickets WHERE user_id=?", (int(user_id),)
            ) as cur:
                rows = await cur.fetchall()
            ids = [int(row[0]) for row in rows]
            if not ids:
                return 0
            placeholders = ",".join("?" for _ in ids)
            await db.execute(
                f"DELETE FROM ticket_messages WHERE ticket_id IN ({placeholders})", ids
            )
            await db.execute("DELETE FROM tickets WHERE user_id=?", (int(user_id),))
            await db.commit()
            return len(ids)
        finally:
            await db.close()
