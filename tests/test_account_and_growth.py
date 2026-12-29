"""Self-service account deletion, richer export, admin analytics/broadcast, blocked briefing filtering."""
from __future__ import annotations

import time
from types import SimpleNamespace

import aiosqlite

from agenttg import briefing
from agenttg.docs.store import DocumentStore
from agenttg.economy import CreditStore
from agenttg.feedback import FeedbackStore
from agenttg.images.assets import ImageAssetStore
from agenttg.reminders import ReminderStore
from agenttg.telegram import app as app_module
from agenttg.telegram import handlers as h
from agenttg.telegram.account_handlers import (
    DELETE_PROMPT_TEXT,
    build_user_export,
    erase_user_data,
)
from agenttg.telegram.admin_handlers import (
    _broadcast,
    analytics_text,
    handle_admin_text,
    panel_text,
    wipe_user_data,
)
from agenttg.telegram.app import _on_callback
from agenttg.telegram.auth import AuthMiddleware
from agenttg.telegram.handlers import on_status
from agenttg.telegram.keyboards import delete_confirm_keyboard, settings_keyboard
from agenttg.telegram_actions.journal import MessageJournal
from agenttg.usage import UsageStore
from agenttg.user_settings import UserSettingsStore
from agenttg.voice.assets import VoiceAssetStore
from tests.test_telegram_handlers import FakeBot, make_deps


class Query:
    def __init__(self, data):
        self.data = data
        self.answered = False
        self.answer_text = None
        self.edited = None
        self.edits = []
        self.markup = None
        self.message = SimpleNamespace(text="متن قبلی")

    async def answer(self, text=None, show_alert=False):
        self.answered = True
        self.answer_text = text

    async def edit_message_text(self, text, reply_markup=None, **kwargs):
        self.edited = text
        self.edits.append(text)
        self.markup = reply_markup


def _update(query, uid=111, chat_type="private", chat_id=None):
    return SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=uid),
        effective_chat=SimpleNamespace(id=chat_id or uid, type=chat_type),
    )


class FakeCheckpointer:
    def __init__(self):
        self.deleted: list[str] = []

    async def adelete_thread(self, thread_id: str) -> None:
        self.deleted.append(thread_id)


async def _full_deps(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings.db.sqlite_path = tmp_path / "core.db"
    deps.settings_store = UserSettingsStore(tmp_path / "user_settings.db")
    await deps.settings_store.setup()
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.docs = DocumentStore(tmp_path / "documents.db")
    await deps.docs.setup()
    deps.reminders = ReminderStore(tmp_path / "reminders.db")
    await deps.reminders.setup()
    deps.voice_assets = VoiceAssetStore(tmp_path / "va.db", tmp_path / "voice")
    await deps.voice_assets.setup()
    deps.image_assets = ImageAssetStore(tmp_path / "ia.db", tmp_path / "images")
    await deps.image_assets.setup()
    deps.feedback = FeedbackStore(tmp_path / "fb.db")
    await deps.feedback.setup()
    deps.usage_store = UsageStore(tmp_path / "usage.db")
    await deps.usage_store.setup()
    deps.checkpointer = FakeCheckpointer()
    return deps


async def test_self_erase_removes_all_user_data_and_keeps_ledger(settings, tmp_path):
    deps = await _full_deps(settings, tmp_path)
    uid = 111
    await deps.memory.remember(uid, "قهوه دوست دارم")
    await deps.docs.add(uid, "test.txt", [(1, "سلام دنیا")])
    await deps.reminders.add(uid, uid, "یادآوری", time.time() + 3600)
    await deps.voice_assets.add(uid, b"RIFF0000WAVE", "سلام", "lite", "parisa.wav")
    await deps.image_assets.add(uid, b"\x89PNG\r\n", "دریا")
    await deps.settings_store.set(uid, voice_mode="on")
    await deps.settings_store.touch_user(uid)
    await deps.feedback.record(uid, uid, True)
    await deps.usage_store.record(uid, "gpt-4o-mini", 10, 5, 0.01)
    await deps.credits.ensure_welcome(uid)
    deps.user_state[uid] = {"voice_mode": "on"}
    journal = MessageJournal(tmp_path / "actions.db")
    await journal.setup()
    await journal.record(-100123, 1, "کاربر", "سلام گروه", user_id=uid)
    deps.journal = journal

    exported = await build_user_export(deps, uid)
    assert exported["image_assets"] and exported["documents"]
    assert exported["usage_30d"]["calls"] == 1
    assert exported["feedback"]["up"] == 1

    counts = await erase_user_data(deps, uid, ledger_reason="self:delete")
    assert counts["memories"] == 1
    assert counts["documents"] == 1
    assert counts["reminders"] == 1
    assert counts["voice_assets"] == 1
    assert counts["image_assets"] == 1
    assert counts["feedback"] == 1
    assert counts["usage_rows"] == 1
    assert counts["journal_messages"] == 1
    assert counts["settings"] is True
    assert counts["credits_zeroed"] is True
    assert counts["threads"] == 2
    assert set(deps.checkpointer.deleted) == {"chat-111", "inline-111"}

    assert await deps.memory.list_facts(uid) == []
    assert await deps.docs.list(uid) == []
    assert await deps.reminders.list_for_user(uid) == []
    assert await deps.voice_assets.list(uid) == []
    assert await deps.image_assets.list(uid) == []
    assert await deps.settings_store.get(uid) == {}
    assert await deps.settings_store.list_known_users() == []
    assert await journal.get_message(-100123, 1) is None
    assert await deps.credits.balance(uid) == 0
    history = await deps.credits.history(uid, 10)
    assert any(row["reason"] == "self:delete" for row in history)
    assert uid not in deps.user_state


async def test_delete_callbacks_require_confirmation_and_private_chat(settings, tmp_path):
    deps = await _full_deps(settings, tmp_path)
    await deps.memory.remember(111, "راز")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())

    q = Query("account:delete")
    await _on_callback(_update(q, chat_type="group", chat_id=-100), context)
    assert "خصوصی" in q.edited
    assert await deps.memory.list_facts(111)

    q = Query("account:delete")
    await _on_callback(_update(q), context)
    callbacks = [b.callback_data for row in q.markup.inline_keyboard for b in row]
    assert "account:delete:confirm" in callbacks and "account:delete:cancel" in callbacks
    assert await deps.memory.list_facts(111)

    q = Query("account:delete:cancel")
    await _on_callback(_update(q), context)
    assert "لغو شد" in q.edited
    assert await deps.memory.list_facts(111)

    q = Query("account:delete:confirm")
    await _on_callback(_update(q, chat_type="group", chat_id=-100), context)
    assert "خصوصی" in q.edited
    assert await deps.memory.list_facts(111)

    q = Query("account:delete:confirm")
    await _on_callback(_update(q), context)
    assert "حذف شد" in q.edited
    assert await deps.memory.list_facts(111) == []
    callbacks = [b.callback_data for row in q.markup.inline_keyboard for b in row]
    assert callbacks == ["nav:start"]


async def test_delete_command_private_prompt_and_group_refusal(settings, tmp_path):
    deps = await _full_deps(settings, tmp_path)
    sent: list[tuple[str, object]] = []

    class Msg:
        async def reply_text(self, text, reply_markup=None, **kw):
            sent.append((text, reply_markup))

    group_update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=-100, type="group"),
        effective_user=SimpleNamespace(id=111),
        effective_message=Msg(),
        message=Msg(),
    )
    await app_module._cmd_delete(group_update, SimpleNamespace(bot_data={"deps": deps}))
    assert "خصوصی" in sent[-1][0]

    private_update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=111, type="private"),
        effective_user=SimpleNamespace(id=111),
        effective_message=Msg(),
        message=Msg(),
    )
    await app_module._cmd_delete(private_update, SimpleNamespace(bot_data={"deps": deps}))
    assert "تأیید" in sent[-1][0]
    assert sent[-1][1] is not None


async def test_admin_analytics_broadcast_and_wipe_cover_known_users(settings, tmp_path):
    deps = await _full_deps(settings, tmp_path)
    for uid in (222, 333, 444):
        await deps.settings_store.touch_user(uid)
    await deps.settings_store.block(222, "اسپم")
    await deps.credits.add(333, 2, "welcome")
    await deps.feedback.record(444, 444, True)
    await deps.feedback.record(444, 444, False)
    await deps.usage_store.record(444, "gpt-4o-mini", 100, 50, 0.002)

    analytics = await analytics_text(deps)
    assert "تحلیل و رشد" in analytics
    assert "کاربران شناخته‌شده: ۳" in analytics
    assert "۵۰٪" in analytics

    panel = await panel_text(deps)
    assert "کاربران شناخته‌شده: ۳" in panel

    bot = FakeBot()
    result = await _broadcast(deps, bot, admin_id=111, body="سلام همگانی")
    sent_to = [chat_id for chat_id, *_ in bot.sent]
    assert 222 not in sent_to  # مسدودها حذف می‌شوند
    assert 333 in sent_to and 444 in sent_to  # کاربر شناخته‌شده و دارای اعتبار
    assert 111 not in sent_to  # فرستنده حذف می‌شود
    assert "موفق" in result

    q = Query("admin:analytics")
    context = SimpleNamespace(bot_data={"deps": deps, "aliases": None}, bot=FakeBot())
    await _on_callback(_update(q, uid=111), context)
    assert "تحلیل و رشد" in q.edited

    await deps.memory.remember(333, "خاطره")
    counts = await wipe_user_data(deps, 333)
    assert counts["memories"] == 1
    assert counts["credits_zeroed"] is True
    assert counts["threads"] == 2
    assert counts["journal_messages"] == 0

    deps.user_state[111] = {"awaiting_admin_wipe": True}
    reply = await handle_admin_text(deps, bot, 111, 111, "444", aliases=None)
    assert reply is not None and "پاک شد" in reply and "تصویر" in reply


async def test_daily_briefing_skips_blocked_users(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()
    await deps.settings_store.touch_user(555)
    await deps.settings_store.block(555, "اسپم")
    await deps.settings_store.touch_user(666)

    sent_to: list[int] = []

    async def fake_send(d, uid, bot, **kwargs):
        sent_to.append(uid)
        return True

    monkeypatch.setattr(briefing, "send_briefing", fake_send)
    await briefing.run_briefing_for_all(deps, object())
    assert 555 not in sent_to
    assert 666 in sent_to and 222 in sent_to


async def test_auth_touch_is_throttled_per_user(settings, monkeypatch):
    from agenttg.telegram import auth

    touched: list[int] = []

    async def touch(uid):
        touched.append(uid)

    mw = AuthMiddleware(settings, user_touch=touch)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=222),
        effective_chat=SimpleNamespace(type="private", id=1),
        message=None,
        effective_message=None,
    )
    await mw(update, None)
    await mw(update, None)
    assert touched == [222]
    mw._last_touch[222] -= auth._TOUCH_INTERVAL_SECONDS + 1
    await mw(update, None)
    assert touched == [222, 222]


async def test_known_user_stats_counts_activity_windows(tmp_path):
    store = UserSettingsStore(tmp_path / "s.db")
    await store.setup()
    for uid in (1, 2, 3):
        await store.touch_user(uid)
    now = time.time()
    async with aiosqlite.connect(tmp_path / "s.db") as db:
        await db.execute(
            "UPDATE known_users SET last_seen=?, first_seen=? WHERE user_id=1",
            (now - 30 * 86400, now - 30 * 86400),
        )
        await db.execute(
            "UPDATE known_users SET last_seen=?, first_seen=? WHERE user_id=2",
            (now - 3 * 86400, now - 3 * 86400),
        )
        await db.execute(
            "UPDATE known_users SET last_seen=?, first_seen=? WHERE user_id=3",
            (now - 60, now - 60),
        )
        await db.commit()
    stats = await store.known_user_stats()
    assert stats == {"total": 3, "active_24h": 1, "active_7d": 2, "new_7d": 2}


async def test_status_reports_known_users(settings, tmp_path):
    deps = await _full_deps(settings, tmp_path)
    await deps.settings_store.touch_user(555)
    text = await on_status(deps)
    assert "کاربران: ۱" in text


def test_settings_keyboard_and_legal_texts_cover_account_deletion():
    sk = settings_keyboard("off", is_admin=False)
    callbacks = [b.callback_data for row in sk.inline_keyboard for b in row]
    assert "account:delete" in callbacks
    assert "nav:export_send" in callbacks
    assert "/delete" in h.HELP_TEXT
    assert "/delete" in h.PRIVACY_TEXT
    assert "/delete" in h.TERMS_TEXT
    assert "/export" in h.PRIVACY_TEXT
    assert "/redeem" in h.HELP_TEXT
    assert "کد هدیه" in h.START_TEXT
    assert "تیکت" in h.PRIVACY_TEXT and "تیکت" in h.TERMS_TEXT
    assert "تیکت" in DELETE_PROMPT_TEXT
    confirm = [b.callback_data for row in delete_confirm_keyboard().inline_keyboard for b in row]
    assert confirm == ["account:delete:confirm", "account:delete:cancel"]
