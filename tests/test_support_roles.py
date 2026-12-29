"""Roles (admin/support), known_users metadata migration, and command scopes."""
from __future__ import annotations

import time
from types import SimpleNamespace

import aiosqlite
import pytest
from telegram.ext import ApplicationHandlerStop

from agenttg.telegram.app import commands_for
from agenttg.telegram.auth import AuthMiddleware, is_admin, is_allowed, is_staff, is_support
from agenttg.user_settings import UserSettingsStore


class FakeUser:
    def __init__(self, uid, username=None, full_name=None):
        self.id = uid
        self.username = username
        self.full_name = full_name


def _update(uid, username=None, full_name=None, chat_type="private"):
    user = FakeUser(uid, username, full_name)
    message = SimpleNamespace(replies=[], from_user=user)

    async def reply_text(text, **kw):
        message.replies.append(text)

    message.reply_text = reply_text
    return SimpleNamespace(
        effective_user=user,
        effective_chat=SimpleNamespace(type=chat_type, id=uid),
        message=message,
        effective_message=message,
    )


def test_roles_include_support_ids(settings):
    settings.bot.support_ids = [333]
    assert is_support(settings, 333) is True
    assert is_admin(settings, 333) is False
    assert is_staff(settings, 333) is True
    assert is_staff(settings, 111) is True
    assert is_staff(settings, 999) is False
    assert is_allowed(settings, 333) is True


async def test_middleware_allows_support_and_skips_block(settings):
    settings.bot.public = False
    settings.bot.support_ids = [333]

    async def blocked(uid):
        return True

    mw = AuthMiddleware(settings, block_checker=blocked)
    update = _update(333)
    await mw(update, None)
    assert update.message.replies == []

    stranger = _update(444)
    with pytest.raises(ApplicationHandlerStop):
        await mw(stranger, None)


async def test_middleware_touch_passes_metadata_and_backs_off_for_one_arg(settings):
    calls = []

    async def touch_meta(uid, username=None, full_name=None):
        calls.append((uid, username, full_name))

    mw = AuthMiddleware(settings, user_touch=touch_meta)
    await mw(_update(222, "Ali_Test", "علی تست"), None)
    assert calls == [(222, "Ali_Test", "علی تست")]

    legacy = []

    async def touch_one(uid):
        legacy.append(uid)

    mw2 = AuthMiddleware(settings, user_touch=touch_one)
    await mw2(_update(222, "u", "نام"), None)
    assert legacy == [222]


async def test_known_users_migration_metadata_and_search(tmp_path):
    db = tmp_path / "user_settings.db"
    async with aiosqlite.connect(db) as conn:
        await conn.execute(
            "CREATE TABLE known_users (user_id INTEGER PRIMARY KEY, "
            "first_seen REAL NOT NULL, last_seen REAL NOT NULL)"
        )
        await conn.execute("INSERT INTO known_users VALUES (10, 1.0, 2.0)")
        await conn.commit()

    store = UserSettingsStore(db)
    await store.setup()
    async with aiosqlite.connect(db) as conn:
        async with conn.execute("PRAGMA table_info(known_users)") as cur:
            cols = {row[1] for row in await cur.fetchall()}
    assert {"username", "full_name"} <= cols
    assert await store.list_known_users() == [10]

    now = time.time()
    await store.touch_user(10, username="Ali_Dev", full_name="علی توسعه‌دهنده")
    await store.touch_user(20, username="sara", full_name="سارا رضایی")
    await store.touch_user(20)  # نباید نام‌ها را پاک کند
    info = await store.get_known_user(20)
    assert info["username"] == "sara"
    assert info["full_name"] == "سارا رضایی"

    assert [u["user_id"] for u in await store.search_users("sara")] == [20]
    assert [u["user_id"] for u in await store.search_users("توسعه")] == [10]
    assert [u["user_id"] for u in await store.search_users("10")] == [10]
    assert [u["user_id"] for u in await store.search_users("20", limit=8)] == [20]

    records = await store.list_known_user_records()
    assert {r["user_id"] for r in records} == {10, 20}
    assert all(r["last_seen"] >= now - 5 for r in records)

    await store.block(10, "تست")
    assert await store.count_blocked() == 1
    await store.unblock(10)
    assert await store.count_blocked() == 0


def test_command_scopes_for_roles():
    base = commands_for(False)
    admin = commands_for(True)
    support = commands_for(False, is_support=True)
    assert len(base) == 31
    assert len(admin) == 36
    assert len(support) == 32
    assert ("redeem", "ثبت کد هدیه") in base
    assert ("admin", "پنل مدیریت") in base + admin + support
    assert ("payments", "سفارش‌های پرداخت") in admin
    assert ("payments", "سفارش‌های پرداخت") not in support
    assert ("admin", "پنل مدیریت") in support
    assert ("model", "تغییر مدل") not in support
