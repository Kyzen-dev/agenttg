from types import SimpleNamespace

from telegram.error import BadRequest

from agenttg.telegram.app import _on_callback, _safe_edit
from agenttg.telegram_actions.approvals import ApprovalManager
from tests.test_telegram_handlers import make_deps


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answered = False
        self.edited = None
        self.message = SimpleNamespace(text="⚠️ درخواست اکشن حساس")

    async def answer(self, text=None, show_alert=False):
        self.answered = True

    async def edit_message_text(self, text, reply_markup=None):
        self.edited = text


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
