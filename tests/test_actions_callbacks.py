from types import SimpleNamespace

from telegram import InlineKeyboardMarkup
from telegram.error import BadRequest

from agenttg.telegram.app import _on_callback, _safe_edit
from agenttg.telegram_actions.approvals import ApprovalManager
from tests.test_telegram_handlers import FakeBot, make_deps


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answered = False
        self.answer_text = None
        self.edited = None
        self.edits = []
        self.message = SimpleNamespace(text="⚠️ درخواست اکشن حساس")

    async def answer(self, text=None, show_alert=False):
        self.answered = True
        self.answer_text = text

    async def edit_message_text(self, text, reply_markup=None):
        self.edited = text
        self.edits.append(text)


def _update(query, uid=111):
    return SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=uid, full_name="مالک"),
        effective_chat=SimpleNamespace(id=1, type="private"),
    )


async def test_approve_callback_resolves(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings.db.sqlite_path = tmp_path / "core.db"
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    approval_id = await approvals.request("pin_message", {}, actor_id=111)

    query = FakeQuery(f"approve:{approval_id}")
    context = SimpleNamespace(bot_data={"deps": deps, "approvals": approvals}, bot=None)
    await _on_callback(_update(query), context)
    assert await approvals.status(approval_id) == "approved"
    assert "✅" in query.edited


async def test_approve_callback_admin_only(settings, tmp_path):
    deps = make_deps(settings)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    approval_id = await approvals.request("pin_message", {}, actor_id=111)

    query = FakeQuery(f"approve:{approval_id}")
    context = SimpleNamespace(bot_data={"deps": deps, "approvals": approvals}, bot=None)
    await _on_callback(_update(query, uid=222), context)  # 222 مجاز ولی مالک نیست
    assert await approvals.status(approval_id) == "pending"


async def test_safe_edit_ignores_message_not_modified():
    class NoChangeQuery:
        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("Message is not modified: specified new message content")

    await _safe_edit(NoChangeQuery(), "همان متن")  # نباید exception بدهد


async def test_approval_callback_without_manager_reports_error(settings, tmp_path):
    deps = make_deps(settings)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    approval_id = await approvals.request("pin_message", {}, actor_id=111)

    query = FakeQuery(f"approve:{approval_id}")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=None)  # approvals missing
    await _on_callback(_update(query), context)
    assert "آماده نیست" in query.edited
    assert await approvals.status(approval_id) == "pending"


async def test_expire_pending_on_startup(tmp_path):
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    approval_id = await approvals.request("pin_message", {}, actor_id=111)
    assert await approvals.expire_pending() == 1
    assert await approvals.status(approval_id) == "expired"


async def test_nav_chat_guides_user_to_send_message(settings, tmp_path):
    deps = make_deps(settings)
    query = FakeQuery("nav:chat")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=None)
    await _on_callback(_update(query), context)
    assert "مستقیم به هوش مصنوعی" in query.edited


async def test_safe_edit_reraises_real_errors():
    class RealErrorQuery:
        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("Chat not found")

    try:
        await _safe_edit(RealErrorQuery(), "متن")
    except BadRequest as exc:
        assert "Chat not found" in str(exc)
    else:
        raise AssertionError("خطای واقعی نباید نادیده گرفته شود")


async def test_safe_edit_ignores_deleted_message():
    class GoneQuery:
        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("Message to edit not found")

    await _safe_edit(GoneQuery(), "متن")  # نباید exception بدهد


async def test_approve_callback_after_message_deleted(settings, tmp_path):
    deps = make_deps(settings)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    approval_id = await approvals.request("pin_message", {}, actor_id=111)

    class GoneQuery(FakeQuery):
        def __init__(self, data):
            super().__init__(data)
            self.message = None

        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("Message to edit not found")

    query = GoneQuery(f"approve:{approval_id}")
    context = SimpleNamespace(bot_data={"deps": deps, "approvals": approvals}, bot=None)
    await _on_callback(_update(query), context)
    assert await approvals.status(approval_id) == "approved"


async def test_research_preset_answers_immediately_and_runs_research(settings, monkeypatch):
    from agenttg.telegram import research_handlers as rh
    from agenttg.telegram.keyboards import RESEARCH_PRESETS

    calls = []

    async def fake_on_research(deps, chat_id, uid, text, bot, *, fast=False):
        calls.append((chat_id, uid, text, fast))
        return "پاسخ"

    monkeypatch.setattr(rh, "on_research", fake_on_research)
    deps = make_deps(settings)
    query = FakeQuery("research:q:0")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=None)
    await _on_callback(_update(query), context)
    assert query.answer_text and "🔍" in query.answer_text
    assert any("در حال تحقیق" in text and RESEARCH_PRESETS[0][0] in text for text in query.edits)
    assert "تحقیق آماده شد" in query.edited
    assert calls == [(1, 111, RESEARCH_PRESETS[0][1], False)]


async def test_research_fast_preset_uses_utility_model(settings, monkeypatch):
    from agenttg.telegram import research_handlers as rh

    calls = []

    async def fake_on_research(deps, chat_id, uid, text, bot, *, fast=False):
        calls.append(fast)

    monkeypatch.setattr(rh, "on_research", fake_on_research)
    deps = make_deps(settings)
    query = FakeQuery("research:f:1")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=None)
    await _on_callback(_update(query), context)
    assert calls == [True]


async def test_safe_edit_returns_false_for_media_message_without_text():
    class MediaQuery:
        def __init__(self):
            self.markup_called = False

        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("There is no text in the message to edit")

        async def edit_message_reply_markup(self, reply_markup=None):
            self.markup_called = True

    query = MediaQuery()
    assert await _safe_edit(query, "متن", reply_markup=InlineKeyboardMarkup([])) is False
    assert query.markup_called is False


async def test_safe_edit_applies_markup_on_not_modified():
    class NoChangeQuery:
        def __init__(self):
            self.markup = None

        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("Message is not modified: specified new message content")

        async def edit_message_reply_markup(self, reply_markup=None):
            self.markup = reply_markup

    query = NoChangeQuery()
    markup = InlineKeyboardMarkup([])
    assert await _safe_edit(query, "همان متن", reply_markup=markup) is True
    assert query.markup is markup


async def test_nav_start_on_media_message_sends_full_menu(settings):
    from agenttg.telegram import handlers as h

    class MediaQuery(FakeQuery):
        def __init__(self):
            super().__init__("nav:start")
            self.message = SimpleNamespace(text=None)

        async def edit_message_text(self, text, reply_markup=None):
            raise BadRequest("There is no text in the message to edit")

        async def edit_message_reply_markup(self, reply_markup=None):
            raise BadRequest("There is no text in the message to edit")

    deps = make_deps(settings)
    query = MediaQuery()
    bot = FakeBot()
    context = SimpleNamespace(bot_data={"deps": deps}, bot=bot)
    await _on_callback(_update(query), context)
    assert bot.sent and bot.sent[-1][1] == h.START_TEXT
    markup = bot.sent[-1][2]
    assert any(row and row[0].callback_data == "nav:weekly" for row in markup.inline_keyboard)


async def test_nav_start_from_inline_message_sends_private_menu(settings):
    from agenttg.telegram import handlers as h

    class InlineQuery(FakeQuery):
        def __init__(self):
            super().__init__("nav:start")
            self.inline_message_id = "im-1"
            self.message = None

    deps = make_deps(settings)
    query = InlineQuery()
    bot = FakeBot()
    context = SimpleNamespace(bot_data={"deps": deps}, bot=bot)
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=111, full_name="مالک"),
        effective_chat=None,
    )
    await _on_callback(update, context)
    assert "منوی اصلی" in query.edited
    assert bot.sent and bot.sent[-1][0] == 111
    assert bot.sent[-1][1] == h.START_TEXT
    markup = bot.sent[-1][2]
    assert any(row and row[0].callback_data == "nav:weekly" for row in markup.inline_keyboard)
