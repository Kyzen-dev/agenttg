import pytest
from telegram.ext import ApplicationHandlerStop

from agenttg.telegram.auth import AuthMiddleware, is_admin, is_allowed


class FakeUser:
    def __init__(self, uid):
        self.id = uid


class FakeMessage:
    def __init__(self, uid):
        self.from_user = FakeUser(uid)
        self.replies = []

    async def reply_text(self, text, **kw):
        self.replies.append(text)


class FakeUpdate:
    def __init__(self, uid):
        self.message = FakeMessage(uid)
        self.effective_user = FakeUser(uid)
        self.effective_chat = type("Chat", (), {"type": "private", "id": 1})()


def test_is_allowed_and_admin(settings):
    assert is_allowed(settings, 111) is True
    assert is_allowed(settings, 222) is True
    assert is_allowed(settings, 333) is False
    assert is_admin(settings, 111) is True
    assert is_admin(settings, 222) is False


def test_public_bot_allows_everyone_but_admin_stays_scoped(settings):
    settings.bot.public = True
    settings.bot.admin_ids = [766810509]
    settings.bot.allowed_user_ids = []
    assert is_allowed(settings, 999999) is True
    assert is_admin(settings, 999999) is False
    assert is_admin(settings, 766810509) is True


async def test_middleware_blocks_stranger(settings):
    mw = AuthMiddleware(settings)
    update = FakeUpdate(333)
    with pytest.raises(ApplicationHandlerStop):
        await mw(update, None)
    assert update.message.replies == ["⛔ دسترسی ندارید"]


async def test_middleware_allows_member(settings):
    mw = AuthMiddleware(settings)
    update = FakeUpdate(222)
    await mw(update, None)
    assert update.message.replies == []
