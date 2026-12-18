import asyncio
from types import SimpleNamespace

from fastmcp import Client

from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.server import build_server


class FakeActionsBot:
    def __init__(self):
        self.sent = []
        self.pinned = []
        self.deleted = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=42)

    async def pin_chat_message(self, chat_id, message_id, **kw):
        self.pinned.append((chat_id, message_id))

    async def delete_message(self, chat_id, message_id, **kw):
        self.deleted.append((chat_id, message_id))

    async def get_chat(self, chat_id):
        return SimpleNamespace(id=chat_id, title="گروه تست", type="group")

    async def set_message_reaction(self, chat_id, message_id, reaction=None):
        return True

    async def send_poll(self, chat_id, question, options):
        return SimpleNamespace(message_id=43)


async def _wait_approval_message(bot, timeout=3):
    for _ in range(int(timeout / 0.05)):
        if any("⚠️" in t for _, t in bot.sent):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("approval message was not sent")


async def _wait_pending(approvals, timeout=3):
    for _ in range(int(timeout / 0.05)):
        if await aiosqlite_pending(approvals):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("approval request was not created")


async def aiosqlite_pending(approvals):
    import aiosqlite

    async with aiosqlite.connect(approvals._db) as db:
        async with db.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'") as cur:
            return (await cur.fetchone())[0] > 0


async def _server(settings, tmp_path):
    settings.db.sqlite_path = tmp_path / "core.db"
    bot = FakeActionsBot()
    mcp = await build_server(settings, bot=bot)
    return mcp, bot


async def test_read_tools(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    from agenttg.telegram_actions.journal import MessageJournal
    from agenttg.telegram_actions.server import actions_db_path

    j = MessageJournal(actions_db_path(settings))
    await j.setup()
    await j.record(-100, 1, "علی", "سلام بچه‌ها")

    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_chat_history",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": -100},
        )
        assert "سلام بچه‌ها" in result.data
        info = await client.call_tool(
            "get_chat_info",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": -100},
        )
        assert info.data["title"] == "گروه تست"


async def test_write_tool_send_message(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool("send_message", {"chat_id": 1, "text": "سلام", "requester_chat_id": 1})
        assert "✅" in result.data
    assert (1, "سلام") in bot.sent


async def test_sensitive_pin_with_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool("pin_message", {"chat_id": -100, "message_id": 5}))
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        assert bot.pinned == []  # هنوز اجرا نشده — منتظر تأیید
        assert any("⚠️" in t for _, t in bot.sent)  # درخواست تأیید برای مالک اومده
        await approvals.resolve(1, True, approver_id=111)
        result = await task
        assert "📌" in result.data
    assert bot.pinned == [(-100, 5)]


async def test_sensitive_delete_denied(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool("delete_messages", {"chat_id": -100, "message_ids": [1, 2]}))
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        await approvals.resolve(1, False, approver_id=111)
        result = await task
        assert "❌" in result.data
    assert bot.deleted == []


async def test_send_message_to_other_chat_requires_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool("send_message", {"chat_id": 999, "text": "سلام", "requester_id": 222, "requester_chat_id": 111})
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        assert (999, "سلام") not in bot.sent  # هنوز اجرا نشده
        await approvals.resolve(1, True, approver_id=111)
        result = await task
        assert "✅" in result.data
    assert (999, "سلام") in bot.sent


async def test_send_message_same_chat_audits_real_requester(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        await client.call_tool("send_message", {"chat_id": 111, "text": "سلام", "requester_id": 222, "requester_chat_id": 111})
    from agenttg.telegram_actions.audit import AuditLog

    rows = await AuditLog(str(tmp_path / "actions.db")).recent(1)
    assert rows[0]["actor_id"] == 222
    assert rows[0]["result"] == "done"


async def test_failed_sensitive_action_writes_failed_audit(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async def failing_pin(chat_id, message_id):
        raise RuntimeError("not admin")

    bot.pin_chat_message = failing_pin
    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool("pin_message", {"chat_id": -100, "message_id": 5}))
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        await approvals.resolve(1, True, approver_id=111)
        result = await task
        assert "خطا" in result.data
    from agenttg.telegram_actions.audit import AuditLog

    rows = await AuditLog(str(tmp_path / "actions.db")).recent(1)
    assert rows[0]["result"] == "failed"


async def test_send_poll_executes_in_current_chat(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "send_poll",
            {"chat_id": -100123, "question": "جلسه کی باشد؟", "options": ["شنبه", "یکشنبه"], "requester_id": 111, "requester_chat_id": -100123},
        )
        assert "📊" in result.data


async def test_resolve_recipient_uses_alias(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    from agenttg.telegram_actions.aliases import AliasStore
    from agenttg.telegram_actions.server import actions_db_path

    aliases = AliasStore(actions_db_path(settings))
    await aliases.setup()
    await aliases.set(222, "علی", 777, "علی رضایی")

    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_recipient",
            {"query": "علی", "requester_id": 222, "requester_chat_id": -100},
        )
        assert result.data["chat_id"] == 777


async def test_resolve_recipient_by_name_and_id(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    from agenttg.telegram_actions.journal import MessageJournal
    from agenttg.telegram_actions.server import actions_db_path

    journal = MessageJournal(actions_db_path(settings))
    await journal.setup()
    await journal.record(-100, 1, "علی رضایی", "سلام", user_id=555)

    async with Client(mcp) as client:
        by_name = await client.call_tool(
            "resolve_recipient",
            {"query": "علی", "requester_id": 222, "requester_chat_id": -100},
        )
        assert by_name.data["candidates"][0]["user_id"] == 555

        by_id = await client.call_tool(
            "resolve_recipient",
            {"query": "123", "requester_id": 222, "requester_chat_id": -100},
        )
        assert by_id.data["chat_id"] == 123
