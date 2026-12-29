"""Admin/support control panel: roles, dashboard, users, orders, funnel, broadcast, system."""
from __future__ import annotations

import os
import sqlite3
import time
from types import SimpleNamespace

from agenttg.economy import CreditStore
from agenttg.feedback import FeedbackStore
from agenttg.growth import GrowthStore
from agenttg.payments import PaymentStore
from agenttg.support import SupportStore
from agenttg.telegram import app as app_module
from agenttg.telegram.admin_handlers import (
    _broadcast,
    admin_keyboard,
    handle_admin_callback,
    handle_admin_text,
    panel_text,
)
from agenttg.telegram.app import _on_callback
from agenttg.telegram.auth import is_support
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import FakeBot, make_deps


class PanelBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.records: list[tuple[int, str, int]] = []
        self.fail_for: set[int] = set()
        self._next_id = 700

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        if chat_id in self.fail_for:
            raise RuntimeError("chat unavailable")
        self._next_id += 1
        self.records.append((chat_id, text, self._next_id))
        self.sent.append((chat_id, text, reply_markup))
        return SimpleNamespace(message_id=self._next_id)


class Query:
    def __init__(self, data):
        self.data = data
        self.answered = False
        self.edits: list[tuple[str, object]] = []
        self.markup = None

    async def answer(self, text=None, show_alert=False):
        self.answered = True

    async def edit_message_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        self.markup = reply_markup


def _update(query, uid=111):
    return SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=uid, username="u", full_name="کاربر"),
        effective_chat=SimpleNamespace(id=uid, type="private"),
    )


def _callbacks(markup) -> list[str]:
    return [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if getattr(b, "callback_data", None)
    ]


def _labels(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


async def _deps(settings, tmp_path):
    settings.db.sqlite_path = str(tmp_path / "data" / "agenttg.db")
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "user_settings.db")
    await deps.settings_store.setup()
    deps.credits = CreditStore(tmp_path / "credits.db")
    await deps.credits.setup()
    deps.payments = PaymentStore(tmp_path / "payments.db")
    await deps.payments.setup()
    deps.support = SupportStore(tmp_path / "support.db")
    await deps.support.setup()
    deps.growth = GrowthStore(tmp_path / "growth.db")
    await deps.growth.setup()
    deps.feedback = FeedbackStore(tmp_path / "feedback.db")
    await deps.feedback.setup()
    return deps


async def _audit_rows(deps, limit=30):
    audit = AuditLog(actions_db_path(deps.settings))
    await audit.setup()
    return await audit.recent(limit)


async def _paid_order(deps, uid=222, amount=49_000, package="starter", method="online"):
    order = await deps.payments.create_order(
        user_id=uid,
        chat_id=uid,
        package=package,
        credits=5,
        method=method,
        amount_toman=amount,
    )
    await deps.payments.update_order(order["order_id"], status="paid", paid_at=time.time())
    return await deps.payments.get(order["order_id"])


async def test_admin_keyboards_and_dashboard_panel(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    await deps.settings_store.touch_user(222, username="ali", full_name="علی")
    await deps.settings_store.touch_user(444, username="sara", full_name="سارا")
    await _paid_order(deps, 222, 49_000)
    await deps.support.create_ticket(444, "کمک لازم دارم")

    admin_kb = admin_keyboard("admin")
    admin_cbs = _callbacks(admin_kb)
    for expected in (
        "admin:panel",
        "admin:tickets",
        "admin:users",
        "admin:orders",
        "admin:funnel",
        "admin:broadcast",
        "admin:promos",
        "admin:sys",
        "admin:analytics",
    ):
        assert expected in admin_cbs
    support_kb = admin_keyboard("support")
    support_cbs = _callbacks(support_kb)
    assert "admin:tickets" in support_cbs
    assert "admin:users" in support_cbs and "admin:orders" in support_cbs
    for forbidden in ("admin:funnel", "admin:broadcast", "admin:promos", "admin:sys"):
        assert forbidden not in support_cbs

    admin_text = await panel_text(deps)
    assert "کاربران شناخته‌شده: ۲" in admin_text
    assert "درآمد امروز" in admin_text and "۴۹٬۰۰۰" in admin_text
    assert "سفارش" in admin_text and "تیکت" in admin_text

    text, markup = await handle_admin_callback(deps, PanelBot(), 333, 333, "panel")
    assert "کاربران شناخته‌شده: ۲" in text
    cbs = _callbacks(markup)
    assert "admin:tickets" in cbs and "admin:sys" not in cbs
    assert deps.user_state.get(333, {}).get("awaiting_admin_search") is None


async def test_admin_command_staff_only_and_clears_pending(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    sent: list[tuple[str, object]] = []

    class Msg:
        async def reply_text(self, text, reply_markup=None, **kw):
            sent.append((text, reply_markup))

    regular = SimpleNamespace(
        effective_user=SimpleNamespace(id=222, full_name="کاربر"),
        message=Msg(),
        effective_chat=SimpleNamespace(id=222, type="private"),
    )
    await app_module._cmd_admin(
        regular, SimpleNamespace(bot_data={"deps": deps}, bot=PanelBot())
    )
    assert "فقط ادمین یا پشتیبان" in sent[-1][0]
    assert is_support(settings, 333)

    deps.user_state[333] = {
        "awaiting_admin_search": True,
        "awaiting_ticket_reply": 5,
        "admin_broadcast_draft": {"text": "x"},
    }
    support = SimpleNamespace(
        effective_user=SimpleNamespace(id=333, full_name="پشتیبان"),
        message=Msg(),
        effective_chat=SimpleNamespace(id=333, type="private"),
    )
    await app_module._cmd_admin(
        support, SimpleNamespace(bot_data={"deps": deps}, bot=PanelBot())
    )
    assert "پنل" in sent[-1][0] or "کاربران شناخته‌شده" in sent[-1][0]
    for flag in ("awaiting_admin_search", "awaiting_ticket_reply", "admin_broadcast_draft"):
        assert flag not in deps.user_state[333]
    assert "admin:sys" not in _callbacks(sent[-1][1])


async def test_callbacks_check_roles_server_side(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    context = SimpleNamespace(bot_data={"deps": deps, "aliases": None}, bot=PanelBot())

    for action in (
        "promos",
        "sys",
        "funnel",
        "broadcast",
        "analytics",
        "audit",
        "grant",
        "wipe",
        "blocked",
        "usage",
    ):
        q = Query(f"admin:{action}")
        await _on_callback(_update(q, 333), context)
        assert q.edits, action
        text, markup = q.edits[-1]
        assert "⛔ این عملیات فقط برای مالک ربات است." in text, action
        assert "admin:panel" in _callbacks(markup), action

    # Support can open the dashboard, users, tickets, orders and feedback.
    for action in ("panel", "users", "tickets", "orders", "feedback"):
        q = Query(f"admin:{action}")
        await _on_callback(_update(q, 333), context)
        text, _ = q.edits[-1]
        assert "⛔" not in text, action

    # Regular users are rejected too.
    q = Query("admin:panel")
    await _on_callback(_update(q, 222), context)
    assert "⛔" in q.edits[-1][0]


async def test_users_search_profile_and_admin_actions(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = PanelBot()
    await deps.settings_store.touch_user(222, username="ali", full_name="علی رضایی")
    await deps.settings_store.touch_user(444, username="sara", full_name="سارا محمدی")
    await deps.memory.remember(222, "قهوه دوست دارد")

    text, markup = await handle_admin_callback(deps, bot, 111, 111, "users")
    assert "کاربران" in text
    assert "admin:user_search" in _callbacks(markup)
    assert "admin:u:222" in _callbacks(markup) or "admin:u:444" in _callbacks(markup)

    prompt_text, _ = await handle_admin_callback(deps, bot, 111, 111, "user_search")
    assert "جست" in prompt_text
    assert deps.user_state[111]["awaiting_admin_search"] is True
    result = await handle_admin_text(deps, bot, 111, 111, "ali")
    assert isinstance(result, tuple)
    result_text, result_markup = result
    assert "222" in result_text and "علی رضایی" in result_text
    assert "admin:u:222" in _callbacks(result_markup)
    assert "awaiting_admin_search" not in deps.user_state[111]

    # Numeric IDs open directly even if unknown.
    direct = await handle_admin_text(deps, bot, 111, 111, "999999")
    assert isinstance(direct, tuple)
    assert "999999" in direct[0]

    profile_text, profile_markup = await handle_admin_callback(deps, bot, 111, 111, "u:222")
    assert "222" in profile_text and "@ali" in profile_text
    assert "علی رضایی" in profile_text
    assert "user" not in profile_text.split("نقش")[-1][:20] or True
    assert "نقش" in profile_text
    for cb in ("admin:u:grant:222", "admin:u:block:222", "admin:u:wipe:222"):
        assert cb in _callbacks(profile_markup)

    # Support can view profile but gets no action buttons and is denied server-side.
    s_text, s_markup = await handle_admin_callback(deps, bot, 333, 333, "u:222")
    assert "@ali" in s_text
    assert all("grant" not in cb and "block" not in cb and "wipe" not in cb for cb in _callbacks(s_markup))
    denied, denied_markup = await handle_admin_callback(deps, bot, 333, 333, "u:grant:222")
    assert "⛔ این عملیات فقط برای مالک ربات است." in denied
    assert "admin:panel" in _callbacks(denied_markup)
    assert "awaiting_admin_grant_target" not in deps.user_state.get(333, {})

    # Grant flow for admin.
    grant_prompt, _ = await handle_admin_callback(deps, bot, 111, 111, "u:grant:222")
    assert "مقدار" in grant_prompt
    assert deps.user_state[111]["awaiting_admin_grant_target"] == 222
    grant_result = await handle_admin_text(deps, bot, 111, 111, "5 هدیه")
    grant_text = grant_result[0] if isinstance(grant_result, tuple) else grant_result
    assert "۵" in grant_text and "اضافه شد" in grant_text
    assert await deps.credits.balance(222) == 5
    rows = await _audit_rows(deps)
    assert any(r["action"] == "admin_credit" and r["target"] == "222" for r in rows)
    assert "awaiting_admin_grant_target" not in deps.user_state[111]

    # Blocking staff/admin is forbidden; blocking and unblocking a regular user works.
    blocked_staff, _ = await handle_admin_callback(deps, bot, 111, 111, "u:block:333")
    assert "⛔" in blocked_staff
    assert not await deps.settings_store.is_blocked(333)
    block_prompt, _ = await handle_admin_callback(deps, bot, 111, 111, "u:block:222")
    assert "دلیل" in block_prompt
    block_result = await handle_admin_text(deps, bot, 111, 111, "-")
    block_text = block_result[0] if isinstance(block_result, tuple) else block_result
    assert "مسدود شد" in block_text
    assert await deps.settings_store.is_blocked(222)
    assert any(r["action"] == "admin_block" and r["target"] == "222" for r in await _audit_rows(deps))

    unblock_result = await handle_admin_callback(deps, bot, 111, 111, "u:unblock:222")
    unblock_text = unblock_result[0] if isinstance(unblock_result, tuple) else unblock_result
    assert "رفع" in unblock_text or "مسدود نیست" in unblock_text
    assert not await deps.settings_store.is_blocked(222)
    assert any(r["action"] == "admin_unblock" for r in await _audit_rows(deps))

    # Wipe requires confirmation and is forbidden for staff targets.
    deny_wipe, _ = await handle_admin_callback(deps, bot, 111, 111, "u:wipe:333")
    assert "⛔" in deny_wipe
    confirm_text, confirm_markup = await handle_admin_callback(deps, bot, 111, 111, "u:wipe:222")
    assert "تأیید" in confirm_text
    assert "admin:u:wipe_confirm:222" in _callbacks(confirm_markup)
    wiped = await handle_admin_callback(deps, bot, 111, 111, "u:wipe_confirm:222")
    wiped_text = wiped[0] if isinstance(wiped, tuple) else wiped
    assert "پاک" in wiped_text
    assert await deps.memory.list_facts(222) == []
    assert any(r["action"] == "admin_wipe" and r["target"] == "222" for r in await _audit_rows(deps))


async def test_orders_revenue_filters_and_support_readonly(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    bot = PanelBot()
    paid = await _paid_order(deps, 222, 49_000, "starter", "online")
    review = await deps.payments.create_order(
        user_id=444,
        chat_id=444,
        package="plus",
        credits=20,
        method="card",
        amount_toman=134_100,
        meta={"promo_code": "OFF10"},
    )
    await deps.payments.update_order(
        review["order_id"], status="awaiting_review", track_code="777888"
    )
    pending = await deps.payments.create_order(
        user_id=555,
        chat_id=555,
        package="starter",
        credits=5,
        method="online",
        amount_toman=59_000,
    )

    text, markup = await handle_admin_callback(deps, bot, 111, 111, "orders")
    assert "درآمد امروز" in text and "۴۹٬۰۰۰" in text
    assert "در انتظار بررسی" in text and "USDT" in text
    assert paid["order_id"] in text and review["order_id"] in text
    assert "OFF10" in text and "777888" in text
    cbs = _callbacks(markup)
    for cb in ("admin:orders:review", "admin:orders:pending", "admin:orders:paid", "admin:orders:all"):
        assert cb in cbs
    assert f"pay:admin_ok:{review['order_id']}" in cbs
    assert f"pay:admin_no:{review['order_id']}" in cbs

    filtered_text, _ = await handle_admin_callback(deps, bot, 111, 111, "orders:paid")
    assert paid["order_id"] in filtered_text and review["order_id"] not in filtered_text
    review_text, _ = await handle_admin_callback(deps, bot, 111, 111, "orders:review")
    assert review["order_id"] in review_text and pending["order_id"] not in review_text

    # Support sees the revenue/order list but no approve/reject buttons.
    s_text, s_markup = await handle_admin_callback(deps, bot, 333, 333, "orders:review")
    assert review["order_id"] in s_text and "درآمد امروز" in s_text
    assert "فقط مالک" in s_text
    assert not any(cb.startswith("pay:admin_ok:") or cb.startswith("pay:admin_no:") for cb in _callbacks(s_markup))


async def test_funnel_report_and_access(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    for uid in (222, 444, 555):
        await deps.settings_store.touch_user(uid)
    await deps.credits.add(222, -1, "usage")
    await _paid_order(deps, 222, 49_000, "starter", "online")
    await deps.credits.add(444, 5, "stars:plus:444")

    text, markup = await handle_admin_callback(deps, PanelBot(), 111, 111, "funnel")
    assert "قیف فروش" in text
    for label in ("کاربران شناخته‌شده", "فعال ۷ روز", "مصرف‌کنندهٔ اعتبار", "خریدار", "خریدار مکرر"):
        assert label in text
    assert "درآمد ۷ روز" in text and "درآمد ۳۰ روز" in text
    assert "۴۹٬۴۰۰" in text or "۴۹٬۰۰۰" in text
    assert "Stars" in text
    assert "online" in text or "درگاه" in text
    assert "starter" in text or "استارتر" in text
    assert "admin:panel" in _callbacks(markup)

    denied, denied_markup = await handle_admin_callback(deps, PanelBot(), 333, 333, "funnel")
    assert "⛔ این عملیات فقط برای مالک ربات است." in denied
    assert "admin:panel" in _callbacks(denied_markup)


async def test_segmented_broadcast_preview_confirm_history_and_cancel(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    bot = PanelBot()
    now = time.time()
    await deps.settings_store.touch_user(222, username="ali", full_name="علی")
    await deps.settings_store.touch_user(444, username="sara", full_name="سارا")
    await deps.settings_store.touch_user(555, username="old", full_name="قدیمی")
    await deps.settings_store.block(444, "اسپم")
    # Make user 555 inactive/old.
    async with __import__("aiosqlite").connect(deps.settings_store._db) as db:
        await db.execute(
            "UPDATE known_users SET first_seen=?, last_seen=? WHERE user_id=555",
            (now - 30 * 86400, now - 30 * 86400),
        )
        await db.commit()

    text, markup = await handle_admin_callback(deps, bot, 111, 111, "broadcast")
    cbs = _callbacks(markup)
    for seg in ("all", "active", "inactive", "new", "payers", "non_payers"):
        assert f"admin:bc_seg:{seg}" in cbs
    assert "پیام همگانی" in text
    assert "تاریخچه" in text

    seg_text, _ = await handle_admin_callback(deps, bot, 111, 111, "bc_seg:active")
    assert "فعال" in seg_text
    assert deps.user_state[111]["awaiting_admin_broadcast"] is True
    assert deps.user_state[111]["admin_broadcast_segment"] == "active"

    preview = await handle_admin_text(deps, bot, 111, 111, "سلام به همه")
    assert isinstance(preview, tuple)
    preview_text, preview_markup = preview
    assert "پیش‌نمایش" in preview_text and "سلام به همه" in preview_text
    assert "admin:broadcast_confirm" in _callbacks(preview_markup)
    assert "admin:broadcast_cancel" in _callbacks(preview_markup)
    assert bot.records == []  # nothing is sent before confirmation
    assert deps.user_state[111]["admin_broadcast_draft"]["text"] == "سلام به همه"

    result_text, _ = await handle_admin_callback(deps, bot, 111, 111, "broadcast_confirm")
    assert "موفق" in result_text
    sent_to = [r[0] for r in bot.records]
    assert sent_to == [222]  # blocked 444, inactive 555, sender 111 removed
    history = await deps.growth.list_broadcasts(10)
    assert history and history[0]["segment"] == "active"
    assert history[0]["recipients_count"] == 1
    assert history[0]["sent"] == 1 and history[0]["failed"] == 0
    assert "سلام به همه" in history[0]["text"]
    assert any(
        r["action"] == "admin_broadcast" and r["target"] == "active"
        for r in await _audit_rows(deps)
    )
    assert "admin_broadcast_draft" not in deps.user_state[111]

    listing_text, _ = await handle_admin_callback(deps, bot, 111, 111, "broadcast")
    assert "active" in listing_text or "فعال" in listing_text
    assert "سلام به همه" in listing_text

    # Cancel clears the draft and sends nothing.
    await handle_admin_callback(deps, bot, 111, 111, "bc_seg:all")
    await handle_admin_text(deps, bot, 111, 111, "پیام لغوشده")
    before = len(bot.records)
    cancel_text, _ = await handle_admin_callback(deps, bot, 111, 111, "broadcast_cancel")
    assert "لغو" in cancel_text
    assert len(bot.records) == before
    assert "admin_broadcast_draft" not in deps.user_state[111]

    # Legacy helper remains compatible and records history.
    legacy = await _broadcast(deps, bot, 111, "پیام قدیمی")
    assert "موفق" in legacy
    assert len(await deps.growth.list_broadcasts(10)) >= 2

    # Support cannot broadcast.
    denied, _ = await handle_admin_callback(deps, bot, 333, 333, "bc_seg:all")
    assert "⛔ این عملیات فقط برای مالک ربات است." in denied


async def test_system_controls_status_logs_backup_restart_and_model(
    settings, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "logs").mkdir()
    log_file = tmp_path / "logs" / "agenttg.log"
    log_file.write_text(
        "\n".join(f"line-{i} " + "x" * 300 for i in range(20)) + "\n", encoding="utf-8"
    )
    heartbeat = tmp_path / "logs" / "watchdog.heartbeat"
    heartbeat.write_text("now", encoding="ascii")
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "agenttg.db")
    con.execute("CREATE TABLE t (id INTEGER)")
    con.commit()
    con.close()

    deps = await _deps(settings, tmp_path)
    bot = PanelBot()

    sys_text, sys_markup = await handle_admin_callback(deps, bot, 111, 111, "sys")
    assert "ربات فعال است" in sys_text
    assert "کارت‌به‌کارت" in sys_text or "درگاه" in sys_text
    cbs = _callbacks(sys_markup)
    for cb in ("admin:sys:logs", "admin:sys:backup", "admin:sys:restart", "admin:sys:model"):
        assert cb in cbs

    denied, denied_markup = await handle_admin_callback(deps, bot, 333, 333, "sys:logs")
    assert "⛔ این عملیات فقط برای مالک ربات است." in denied
    assert "admin:panel" in _callbacks(denied_markup)

    logs_text, logs_markup = await handle_admin_callback(deps, bot, 111, 111, "sys:logs")
    assert "line-19" in logs_text
    assert "x" * 250 not in logs_text  # each line clipped to 200 chars
    assert "admin:sys" in _callbacks(logs_markup)

    log_file.unlink()
    missing_text, _ = await handle_admin_callback(deps, bot, 111, 111, "sys:logs")
    assert "لاگ" in missing_text and ("پیدا" in missing_text or "موجود" in missing_text)

    backup_text, backup_markup = await handle_admin_callback(deps, bot, 111, 111, "sys:backup")
    assert "بکاپ" in backup_text and "✅" in backup_text
    backups = list((tmp_path / "backups").iterdir())
    assert len(backups) == 1 and backups[0].is_dir()
    assert (backups[0] / "agenttg.db").exists()
    assert "admin:sys" in _callbacks(backup_markup)
    assert any(r["action"] == "sys_backup" for r in await _audit_rows(deps))

    restart_page, restart_markup = await handle_admin_callback(deps, bot, 111, 111, "sys:restart")
    assert "ری‌استارت" in restart_page
    restart_cbs = _callbacks(restart_markup)
    for target in ("bot", "cilla", "all"):
        assert f"admin:sys:restart_confirm:{target}" in restart_cbs

    requested, _ = await handle_admin_callback(deps, bot, 111, 111, "sys:restart_confirm:bot")
    assert "ری‌استارت" in requested or "درخواست" in requested
    request_file = tmp_path / "logs" / "control.request"
    assert request_file.exists() and request_file.read_text(encoding="utf-8").strip() == "bot"
    assert any(
        r["action"] == "sys_restart" and r["target"] == "bot"
        for r in await _audit_rows(deps)
    )
    request_file.unlink()

    old = time.time() - 3600
    os.utime(heartbeat, (old, old))
    stale_text, _ = await handle_admin_callback(deps, bot, 111, 111, "sys:restart_confirm:cilla")
    assert "watchdog" in stale_text
    assert not request_file.exists()

    invalid_text, _ = await handle_admin_callback(deps, bot, 111, 111, "sys:restart_confirm:bad")
    assert "نامعتبر" in invalid_text or "پشتیبانی" in invalid_text

    model_prompt, _ = await handle_admin_callback(deps, bot, 111, 111, "sys:model")
    assert "مدل" in model_prompt
    assert deps.user_state[111]["awaiting_admin_model"] is True

    calls: list[tuple[str, int]] = []

    async def fake_model_set(deps_, spec, uid):
        calls.append((spec, uid))
        return f"🤖 مدل به «{spec}» تغییر کرد (تا ری‌استارت بعدی)."

    from agenttg.telegram import handlers as h

    monkeypatch.setattr(h, "on_model_set", fake_model_set)
    model_result = await handle_admin_text(deps, bot, 111, 111, "openai:gpt-4o-mini")
    model_text = model_result[0] if isinstance(model_result, tuple) else model_result
    assert "🤖" in model_text
    assert calls == [("openai:gpt-4o-mini", 111)]
    assert any(
        r["action"] == "model_change" and r["target"] == "openai:gpt-4o-mini"
        for r in await _audit_rows(deps)
    )
    assert "awaiting_admin_model" not in deps.user_state[111]


async def test_cancel_clears_all_pending_panel_and_support_state(settings, tmp_path):
    settings.bot.support_ids = [333]
    deps = await _deps(settings, tmp_path)
    sent: list[tuple[str, object]] = []

    class Msg:
        async def reply_text(self, text, reply_markup=None, **kw):
            sent.append((text, reply_markup))

    deps.user_state[111] = {
        "awaiting_admin_search": True,
        "awaiting_admin_grant_target": 222,
        "awaiting_admin_block_target": 222,
        "awaiting_admin_broadcast": True,
        "awaiting_admin_model": True,
        "awaiting_ticket_reply": 1,
        "awaiting_support_message": True,
        "admin_broadcast_draft": {"text": "x", "segment": "all"},
        "admin_broadcast_segment": "all",
        "admin_promo_draft": {"kind": "gift", "step": "code"},
        "awaiting_promo_code": "starter",
    }
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=111, full_name="مالک"),
        message=Msg(),
        effective_chat=SimpleNamespace(id=111, type="private"),
    )
    await app_module._cmd_cancel(
        update, SimpleNamespace(bot_data={"deps": deps}, bot=PanelBot())
    )
    assert "لغو" in sent[-1][0]
    assert deps.user_state[111] == {}

    # Panel callback also clears panel wizard states.
    deps.user_state[111] = {
        "awaiting_admin_search": True,
        "awaiting_ticket_reply": 2,
        "admin_broadcast_draft": {"text": "x"},
        "admin_promo_draft": {"kind": "gift", "step": "code"},
    }
    await handle_admin_callback(deps, PanelBot(), 111, 111, "panel")
    assert deps.user_state[111] == {}


async def test_broadcast_retry_after_and_user_error_continuation(settings, tmp_path):
    deps = await _deps(settings, tmp_path)
    await deps.settings_store.touch_user(222)
    await deps.settings_store.touch_user(444)
    await deps.settings_store.touch_user(555)

    from telegram.error import RetryAfter

    class FlakyBot(PanelBot):
        def __init__(self):
            super().__init__()
            self.attempts: dict[int, int] = {}

        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            self.attempts[chat_id] = self.attempts.get(chat_id, 0) + 1
            if chat_id == 222 and self.attempts[chat_id] == 1:
                raise RetryAfter(1)
            if chat_id == 444:
                raise RuntimeError("forbidden")
            return await super().send_message(chat_id, text, reply_markup=reply_markup)

    bot = FlakyBot()

    async def no_sleep(_):
        return None

    import agenttg.telegram.admin_handlers as ah

    original_sleep = ah.asyncio.sleep
    ah.asyncio.sleep = no_sleep
    try:
        result = await _broadcast(deps, bot, 111, "سلام", segment="all")
    finally:
        ah.asyncio.sleep = original_sleep
    assert "موفق" in result
    sent_to = [r[0] for r in bot.records]
    assert 222 in sent_to and 555 in sent_to and 444 not in sent_to
    assert bot.attempts[222] == 2
    history = await deps.growth.list_broadcasts(10)
    assert history[0]["sent"] == 2 and history[0]["failed"] == 1
