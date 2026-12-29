"""Support ticket flow: /support, staff notifications, replies, callbacks, audit."""
from __future__ import annotations

from types import SimpleNamespace

from agenttg.economy import CreditStore
from agenttg.growth import GrowthStore
from agenttg.support import SupportStore
from agenttg.telegram import app as app_module
from agenttg.telegram.support_handlers import (
    handle_support_callback,
    handle_support_reply_to_message,
    handle_ticket_input,
    handle_ticket_reply_input,
    submit_user_support,
    support_prompt,
    ticket_view,
    tickets_text,
)
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import FakeBot, make_deps


class TicketBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.fail_for: set[int] = set()
        self.records: list[tuple[int, str, int]] = []
        self._next_id = 500

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        if chat_id in self.fail_for:
            raise RuntimeError("chat unavailable")
        self._next_id += 1
        msg_id = self._next_id
        self.records.append((chat_id, text, msg_id))
        self.sent.append((chat_id, text, reply_markup))
        return SimpleNamespace(message_id=msg_id)


async def _deps(settings, tmp_path):
    settings.db.sqlite_path = str(tmp_path / "core.db")
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "user_settings.db")
    await deps.settings_store.setup()
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.support = SupportStore(tmp_path / "support.db")
    await deps.support.setup()
    deps.growth = GrowthStore(tmp_path / "growth.db")
    await deps.growth.setup()
    return deps


def _callbacks(markup) -> list[str]:
    return [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if getattr(b, "callback_data", None)
    ]


def _user(uid=222, username="ali", full_name="علی رضایی"):
    return SimpleNamespace(id=uid, username=username, full_name=full_name, first_name=full_name)


async def _audit_rows(deps):
    audit = AuditLog(actions_db_path(deps.settings))
    await audit.setup()
    return await audit.recent(20)


async def test_support_creates_ticket_and_notifies_all_staff(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    bot.fail_for.add(333)

    text = await submit_user_support(deps, bot, _user(), "سلام، پرداخت من تأیید نشده")
    assert "ثبت شد" in text and "#T" in text
    ticket = await deps.support.get_active_ticket(222)
    assert ticket is not None and ticket["status"] == "open"
    assert ticket["id"] == 1
    msgs = await deps.support.list_messages(ticket["id"])
    assert len(msgs) == 1 and msgs[0]["sender"] == "user"
    assert "پرداخت من" in msgs[0]["body"]

    admin_messages = [r for r in bot.records if r[0] == 111]
    assert len(admin_messages) == 1
    assert f"#T{ticket['id']}" in admin_messages[0][1]
    assert "علی رضایی" in admin_messages[0][1] and "@ali" in admin_messages[0][1]
    markup = bot.sent[0][2]
    cbs = _callbacks(markup)
    assert f"admin:ticket:view:{ticket['id']}" in cbs
    assert f"admin:ticket:reply:{ticket['id']}" in cbs
    assert f"admin:ticket:close:{ticket['id']}" in cbs

    # A failed send to one support staff never loses the ticket or stops others.
    bot.fail_for.clear()
    again = await submit_user_support(deps, bot, _user(), "پیام دوم")
    assert "ثبت شد" in again
    ticket2 = await deps.support.get_active_ticket(222)
    assert ticket2["id"] == ticket["id"]
    assert len(await deps.support.list_tickets()) == 1
    assert len(await deps.support.list_messages(ticket["id"])) == 2
    assert any(r[0] == 333 for r in bot.records)


async def test_export_and_erase_include_support_tickets(settings, tmp_path):
    from agenttg.telegram.account_handlers import build_user_export, erase_user_data

    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "مشکل ورود به حساب")

    exported = await build_user_export(deps, 222)
    assert exported["support_tickets"]
    ticket = exported["support_tickets"][0]
    assert ticket["status"] == "open"
    assert ticket["messages"][0]["body"] == "مشکل ورود به حساب"

    counts = await erase_user_data(deps, 222, ledger_reason="self:delete")
    assert counts["support_tickets"] == 1
    assert await deps.support.list_for_user(222) == []
    assert await deps.support.list_messages(ticket["id"]) == []


async def test_support_empty_text_rate_limit_and_pending_input(settings, tmp_path):
    settings.bot.support_ids = []
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()

    empty = await submit_user_support(deps, bot, _user(), "   ")
    assert "/support" in empty

    prompt_text, prompt_markup = await support_prompt(deps, 222)
    assert "متن پیام" in prompt_text and "/cancel" in prompt_text
    assert deps.user_state[222]["awaiting_support_message"] is True
    assert "nav:start" in _callbacks(prompt_markup)

    canceled = await handle_ticket_input(deps, bot, _user(), "/cancel")
    assert "لغو" in canceled
    assert "awaiting_support_message" not in deps.user_state[222]
    assert await deps.support.list_tickets() == []

    await support_prompt(deps, 222)
    created = await handle_ticket_input(deps, bot, _user(), "مشکل در ورود")
    assert "ثبت شد" in created
    assert "awaiting_support_message" not in deps.user_state[222]
    assert await deps.support.count_for_user(222) == 1

    # Non-staff users are subject to the shared rate limiter.
    deps.rate_limiter = SimpleNamespace(check=lambda uid: (False, 12.4))
    limited = await submit_user_support(deps, bot, _user(), "پیام بعدی")
    assert "آرام" in limited and "۱۲" in limited


async def test_user_reply_to_staff_message_appends_and_reopens(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "سؤال اول")
    ticket = await deps.support.get_active_ticket(222)

    await handle_support_callback(deps, bot, 111, "reply", str(ticket["id"]))
    reply_text, reply_markup = await handle_ticket_reply_input(
        deps, bot, 111, 111, "پاسخ پشتیبانی"
    )
    assert "ارسال شد" in reply_text
    assert f"admin:ticket:view:{ticket['id']}" in _callbacks(reply_markup)
    user_messages = [r for r in bot.records if r[0] == 222]
    assert user_messages and "پاسخ پشتیبانی" in user_messages[-1][1]
    staff_msg_id = user_messages[-1][2]
    stored = await deps.support.list_messages(ticket["id"])
    assert stored[-1]["sender"] == "staff"
    assert stored[-1]["telegram_message_id"] == staff_msg_id
    assert (await deps.support.get_ticket(ticket["id"]))["status"] == "pending"

    # Staff reply is stored and audited.
    rows = await _audit_rows(deps)
    assert any(
        r["action"] == "ticket_reply" and r["target"] == str(ticket["id"]) for r in rows
    )

    # User replying to that bot message routes into the same ticket, before AI.
    before_staff_cards = len([r for r in bot.records if r[0] == 333])
    reply_message = SimpleNamespace(
        text="ممنون، یک سؤال دیگر",
        message_id=900,
        reply_to_message=SimpleNamespace(message_id=staff_msg_id),
    )
    handled = await handle_support_reply_to_message(deps, bot, _user(), reply_message)
    assert handled and "اضافه شد" in handled
    stored = await deps.support.list_messages(ticket["id"])
    assert stored[-1]["sender"] == "user"
    assert "سؤال دیگر" in stored[-1]["body"]
    assert (await deps.support.get_ticket(ticket["id"]))["status"] == "open"
    assert len([r for r in bot.records if r[0] == 333]) == before_staff_cards + 1

    # Unrelated reply message is ignored (returns None).
    unrelated = SimpleNamespace(
        text="سلام",
        message_id=901,
        reply_to_message=SimpleNamespace(message_id=123456),
    )
    assert await handle_support_reply_to_message(deps, bot, _user(), unrelated) is None


async def test_staff_reply_failure_keeps_state_and_success_persists(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "پیام کاربر")

    await handle_support_callback(deps, bot, 111, "reply", "1")
    assert deps.user_state[111]["awaiting_ticket_reply"] == 1
    bot.fail_for.add(222)
    error_text, _ = await handle_ticket_reply_input(deps, bot, 111, 111, "پاسخ ناموفق")
    assert "ناموفق" in error_text and "ذخیره نشد" in error_text
    msgs = await deps.support.list_messages(1)
    assert len(msgs) == 1 and msgs[0]["sender"] == "user"
    assert (await deps.support.get_ticket(1))["status"] == "open"
    # awaiting state stays so the staff member can retry immediately.
    assert deps.user_state[111]["awaiting_ticket_reply"] == 1
    assert not any(r["action"] == "ticket_reply" for r in await _audit_rows(deps))

    bot.fail_for.clear()
    ok_text, _ = await handle_ticket_reply_input(deps, bot, 111, 111, "پاسخ موفق")
    assert "ارسال شد" in ok_text
    assert "awaiting_ticket_reply" not in deps.user_state[111]
    msgs = await deps.support.list_messages(1)
    assert msgs[-1]["sender"] == "staff" and msgs[-1]["body"] == "پاسخ موفق"
    assert any(r["action"] == "ticket_reply" for r in await _audit_rows(deps))

    # Cancel token clears the pending reply.
    await handle_support_callback(deps, bot, 111, "reply", "1")
    canceled, _ = await handle_ticket_reply_input(deps, bot, 111, 111, "لغو")
    assert "لغو" in canceled
    assert "awaiting_ticket_reply" not in deps.user_state[111]


async def test_staff_reply_store_failure_sends_nothing_and_keeps_state(
    settings, tmp_path, monkeypatch
):
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "پیام کاربر")
    await handle_support_callback(deps, bot, 111, "reply", "1")
    before = len([r for r in bot.records if r[0] == 222])

    async def broken(*args, **kwargs):
        raise RuntimeError("db locked")

    monkeypatch.setattr(deps.support, "add_staff_message", broken)
    text, _ = await handle_ticket_reply_input(deps, bot, 111, 111, "پاسخ")
    assert "ذخیره" in text and "ناموفق" in text
    assert len([r for r in bot.records if r[0] == 222]) == before
    assert deps.user_state[111]["awaiting_ticket_reply"] == 1
    assert (await deps.support.get_ticket(1))["status"] == "open"
    assert len(await deps.support.list_messages(1)) == 1


async def test_staff_reply_failure_restores_closed_ticket_metadata(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "پیام کاربر")
    await deps.support.set_status(1, "closed")
    closed = await deps.support.get_ticket(1)
    assert closed["status"] == "closed" and closed["closed_at"] is not None
    deps.user_state.setdefault(111, {})["awaiting_ticket_reply"] = 1
    bot.fail_for.add(222)

    text, _ = await handle_ticket_reply_input(deps, bot, 111, 111, "پاسخ")
    assert "ناموفق" in text
    restored = await deps.support.get_ticket(1)
    assert restored["status"] == "closed"
    assert restored["closed_at"] == closed["closed_at"]
    assert restored["updated_at"] == closed["updated_at"]
    assert len(await deps.support.list_messages(1)) == 1


async def test_support_callbacks_roles_close_reopen_and_view(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    await submit_user_support(deps, bot, _user(), "متن اول " + "x" * 2000)
    await deps.support.append_user_message(1, "پیام دوم")
    await deps.support.append_user_message(1, "پیام سوم")

    # Regular user cannot use staff ticket callbacks.
    denied_text, denied_markup = await handle_support_callback(deps, bot, 222, "view", "1")
    assert "⛔" in denied_text
    assert "admin:panel" in _callbacks(denied_markup)

    # Support staff can view the ticket; last messages are shown and bounded.
    view_text, view_markup = await ticket_view(deps, 1)
    assert "#T1" in view_text and "باز" in view_text
    assert len(view_text) <= 4096
    assert "admin:ticket:reply:1" in _callbacks(view_markup)
    assert "admin:ticket:close:1" in _callbacks(view_markup)

    listing_text, listing_markup = await tickets_text(deps)
    assert "تیکت" in listing_text and "#T1" in listing_text
    assert "admin:ticket:view:1" in _callbacks(listing_markup)

    closed_text, closed_markup = await handle_support_callback(deps, bot, 333, "close", "1")
    assert "بسته شد" in closed_text
    assert (await deps.support.get_ticket(1))["status"] == "closed"
    assert "admin:ticket:reopen:1" in _callbacks(closed_markup)
    assert any(
        r["action"] == "ticket_close" and r["target"] == "1" for r in await _audit_rows(deps)
    )

    reopened_text, _ = await handle_support_callback(deps, bot, 333, "reopen", "1")
    assert "باز شد" in reopened_text
    assert (await deps.support.get_ticket(1))["status"] == "open"
    assert any(r["action"] == "ticket_reopen" for r in await _audit_rows(deps))

    # Message bodies in the view stay within Telegram's limit.
    long_text, _ = await ticket_view(deps, 1)
    assert len(long_text) <= 4096


async def test_support_command_fallback_without_store(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    deps.support = None
    bot = TicketBot()
    sent: list[tuple[str, object]] = []

    class Msg:
        async def reply_text(self, text, reply_markup=None, **kw):
            sent.append((text, reply_markup))

    update = SimpleNamespace(
        effective_user=_user(),
        message=Msg(),
        effective_chat=SimpleNamespace(id=222, type="private"),
    )
    context = SimpleNamespace(bot=bot, bot_data={"deps": deps}, args=["سلام"])
    await app_module._cmd_support(update, context)
    assert "فرستاده شد" in sent[-1][0]
    assert any(r[0] == 111 for r in bot.records)


async def test_app_routes_support_pending_and_ticket_reply_before_ai(
    settings, tmp_path, monkeypatch
):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = TicketBot()
    graph_calls = []

    from agenttg.telegram import handlers as h

    async def fake_on_text(deps_, chat_id, uid, text, bot_):
        graph_calls.append(("ai", text))
        return "پاسخ"

    monkeypatch.setattr(h, "on_text", fake_on_text)

    class Msg:
        def __init__(self, text, reply_to=None):
            self.text = text
            self.reply_to_message = reply_to
            self.sent: list[tuple[str, object]] = []

        async def reply_text(self, text, reply_markup=None, **kw):
            self.sent.append((text, reply_markup))

    # 1) awaiting_support_message consumes the next private text.
    await support_prompt(deps, 222)
    msg = Msg("مشکل حساب")
    update = SimpleNamespace(
        effective_user=_user(),
        effective_message=msg,
        message=msg,
        effective_chat=SimpleNamespace(id=222, type="private"),
    )
    await app_module._on_text(update, SimpleNamespace(bot=bot, bot_data={"deps": deps}))
    assert msg.sent and "ثبت شد" in msg.sent[-1][0]
    assert graph_calls == []

    # 2) staff awaiting_ticket_reply consumes text and delivers to user.
    await handle_support_callback(deps, bot, 333, "reply", "1")
    staff_msg = Msg("پاسخ کارمند")
    staff_update = SimpleNamespace(
        effective_user=SimpleNamespace(id=333, username="support", full_name="پشتیبان"),
        effective_message=staff_msg,
        message=staff_msg,
        effective_chat=SimpleNamespace(id=333, type="private"),
    )
    await app_module._on_text(
        staff_update, SimpleNamespace(bot=bot, bot_data={"deps": deps})
    )
    assert staff_msg.sent and "ارسال شد" in staff_msg.sent[-1][0]
    assert graph_calls == []
    staff_message_id = [r for r in bot.records if r[0] == 222][-1][2]

    # 3) user reply to that bot message routes to the ticket, not AI.
    reply = Msg(
        "پیگیری کاربر",
        reply_to=SimpleNamespace(message_id=staff_message_id),
    )
    user_update = SimpleNamespace(
        effective_user=_user(),
        effective_message=reply,
        message=reply,
        effective_chat=SimpleNamespace(id=222, type="private"),
    )
    await app_module._on_text(
        user_update, SimpleNamespace(bot=bot, bot_data={"deps": deps})
    )
    assert reply.sent and "اضافه شد" in reply.sent[-1][0]
    assert graph_calls == []
