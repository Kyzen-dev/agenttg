import asyncio

from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.safety import classify


def test_classify_levels():
    assert classify("search_chat_history") == "read"
    assert classify("send_message") == "write_chat"
    assert classify("delete_messages") == "sensitive"
    assert classify("pin_message") == "sensitive"
    assert classify("unknown_future_action") == "sensitive"  # پیش‌فرض محتاط


async def test_approval_cross_instance(tmp_path):
    db = str(tmp_path / "a.db")
    a = ApprovalManager(db)
    b = ApprovalManager(db)
    await a.setup()
    await b.setup()
    approval_id = await a.request("pin_message", {"chat_id": 1, "message_id": 5}, actor_id=111)

    async def approve_later():
        await asyncio.sleep(0.2)
        assert await b.resolve(approval_id, True, approver_id=111) is True

    task = asyncio.create_task(approve_later())
    approved = await a.wait(approval_id, timeout=5, poll=0.05)
    await task
    assert approved is True


async def test_approval_denied_and_expired(tmp_path):
    db = str(tmp_path / "a.db")
    a = ApprovalManager(db)
    await a.setup()
    approval_id = await a.request("delete_messages", {}, actor_id=111)
    assert await a.resolve(approval_id, False, approver_id=111) is True
    assert await a.wait(approval_id, timeout=1, poll=0.05) is False

    pending_id = await a.request("pin_message", {}, actor_id=111)
    assert await a.wait(pending_id, timeout=0.2, poll=0.05) is False  # انقضا
    assert await a.resolve(pending_id, True, approver_id=111) is False  # دیگر معتبر نیست
