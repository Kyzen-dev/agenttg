"""Hardening tests for telegram-actions: scoping, approval audit, validation."""
import asyncio
from types import SimpleNamespace

from fastmcp import Client

from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import build_server


class FakeActionsBot:
    def __init__(self, fail_chat_ids=()):
        self.sent = []
        self.pinned = []
        self.deleted = []
        self.reactions = []
        self.polls = []
        self.fail_chat_ids = set(fail_chat_ids)

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        if chat_id in self.fail_chat_ids:
            raise RuntimeError("chat not found")
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=42)

    async def pin_chat_message(self, chat_id, message_id, **kw):
        self.pinned.append((chat_id, message_id))

    async def delete_message(self, chat_id, message_id, **kw):
        self.deleted.append((chat_id, message_id))

    async def get_chat(self, chat_id):
        return SimpleNamespace(id=chat_id, title="گروه تست", type="group")

    async def set_message_reaction(self, chat_id, message_id, reaction=None):
        self.reactions.append((chat_id, message_id, reaction))

    async def send_poll(self, chat_id, question, options):
        self.polls.append((chat_id, question, options))
        return SimpleNamespace(message_id=43)


async def _server(settings, tmp_path, fail_chat_ids=()):
    settings.db.sqlite_path = tmp_path / "core.db"
    bot = FakeActionsBot(fail_chat_ids=fail_chat_ids)
    mcp = await build_server(settings, bot=bot)
    return mcp, bot


async def _pending_count(approvals) -> int:
    import aiosqlite

    async with aiosqlite.connect(approvals._db) as db:
        async with db.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'") as cur:
            return (await cur.fetchone())[0]


async def _wait_pending(approvals, timeout=3):
    for _ in range(int(timeout / 0.05)):
        if await _pending_count(approvals):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("approval request was not created")


async def _wait_approval_message(bot, timeout=3):
    for _ in range(int(timeout / 0.05)):
        if any("⚠️" in t for _, t in bot.sent):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("approval message was not sent")


async def test_react_in_other_chat_requires_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool(
                "react",
                {
                    "chat_id": -100,
                    "message_id": 7,
                    "emoji": "👍",
                    "requester_id": 222,
                    "requester_chat_id": 111,
                },
            )
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        assert bot.reactions == []
        await approvals.resolve(1, True, approver_id=111)
        result = await task
        assert "✅" in result.data
    assert len(bot.reactions) == 1


async def test_react_in_current_chat_is_immediate(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "react",
            {
                "chat_id": 111,
                "message_id": 7,
                "emoji": "👍",
                "requester_id": 222,
                "requester_chat_id": 111,
            },
        )
        assert "✅" in result.data
    assert len(bot.reactions) == 1


async def test_send_poll_in_other_chat_requires_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool(
                "send_poll",
                {
                    "chat_id": -100,
                    "question": "کجا برویم؟",
                    "options": ["شمال", "جنوب"],
                    "requester_id": 222,
                    "requester_chat_id": 111,
                },
            )
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        assert bot.polls == []
        await approvals.resolve(1, True, approver_id=111)
        await task
    assert len(bot.polls) == 1


async def test_send_poll_rejects_invalid_option_count(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "send_poll",
            {
                "chat_id": 111,
                "question": "یک گزینه؟",
                "options": ["فقط یکی"],
                "requester_id": 111,
                "requester_chat_id": 111,
            },
        )
    assert "گزینه" in result.data
    assert bot.polls == []


async def test_sensitive_audit_records_actual_approver(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool("pin_message", {"chat_id": -100, "message_id": 3, "requester_id": 222})
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        await approvals.resolve(1, True, approver_id=111)
        await task

    row = (await AuditLog(str(tmp_path / "actions.db")).recent(1))[0]
    assert row["actor_id"] == 222
    assert row["approved_by"] == 111


async def test_approval_notification_includes_foreign_message_text(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool(
                "send_message",
                {
                    "chat_id": -100,
                    "text": "متن محرمانهٔ ارسال",
                    "requester_id": 222,
                    "requester_chat_id": 111,
                },
            )
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        notice = next(t for _, t in bot.sent if "⚠️" in t)
        assert "متن محرمانهٔ ارسال" in notice
        await approvals.resolve(1, False, approver_id=111)
        await task


async def test_read_tools_block_foreign_chat_for_non_admin(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        blocked = await client.call_tool(
            "search_chat_history",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": 111},
        )
        assert "دسترسی" in blocked.data
        info = await client.call_tool(
            "get_chat_info",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": 111},
        )
        assert "error" in info.data
        allowed = await client.call_tool(
            "get_chat_info",
            {"chat_id": -100, "requester_id": 111, "requester_chat_id": 111},
        )
        assert allowed.data["title"] == "گروه تست"


async def test_approval_broadcast_survives_one_unreachable_admin(settings, tmp_path):
    settings.bot.admin_ids = [111, 222]
    mcp, bot = await _server(settings, tmp_path, fail_chat_ids={111})
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool("pin_message", {"chat_id": -100, "message_id": 3, "requester_id": 222})
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        await approvals.resolve(1, True, approver_id=111)
        result = await task
        assert "📌" in result.data


async def test_denied_action_audits_denied(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()

    async with Client(mcp) as client:
        task = asyncio.create_task(
            client.call_tool("delete_messages", {"chat_id": -100, "message_ids": [1], "requester_id": 222})
        )
        await _wait_pending(approvals)
        await _wait_approval_message(bot)
        await approvals.resolve(1, False, approver_id=111)
        result = await task
        assert "❌" in result.data

    row = (await AuditLog(str(tmp_path / "actions.db")).recent(1))[0]
    assert row["result"] == "denied"
