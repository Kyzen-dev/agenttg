from types import SimpleNamespace

import pytest
from telegram.ext import ApplicationHandlerStop

from agenttg.telegram.app import _on_text
from agenttg.telegram.auth import AuthMiddleware
from tests.test_telegram_handlers import FakeBot, make_deps


def _group_update(text, reply_to_bot=False, uid=222):
    return SimpleNamespace(
        message=SimpleNamespace(
            text=text,
            reply_to_message=(
                SimpleNamespace(from_user=SimpleNamespace(id=999)) if reply_to_bot else None
            ),
            reply_text=None,
        ),
        effective_chat=SimpleNamespace(id=-100, type="group"),
        effective_user=SimpleNamespace(id=uid, full_name="علی رضایی", first_name="علی"),
    )


def _context(deps, bot):
    return SimpleNamespace(bot_data={"deps": deps}, bot=bot)


async def test_group_ignores_non_addressed(settings):
    bot = FakeBot()
    bot.id = 999
    bot.username = "agenttg_bot"
    deps = make_deps(settings)
    await _on_text(_group_update("سلام بچه‌ها"), _context(deps, bot))
    assert deps.graph.calls == []


async def test_group_mention_activates_with_sender_name(settings):
    bot = FakeBot()
    bot.id = 999
    bot.username = "agenttg_bot"
    deps = make_deps(settings)
    await _on_text(_group_update("@agenttg_bot امروز چندمه؟"), _context(deps, bot))
    assert len(deps.graph.calls) == 1
    text_sent = deps.graph.calls[0][0]["messages"][0][1]
    assert text_sent == "علی رضایی: امروز چندمه؟"


async def test_group_reply_to_bot_activates(settings):
    bot = FakeBot()
    bot.id = 999
    bot.username = "agenttg_bot"
    deps = make_deps(settings)
    await _on_text(_group_update("خلاصه کن", reply_to_bot=True), _context(deps, bot))
    assert len(deps.graph.calls) == 1


async def test_auth_silent_in_group_for_stranger(settings):
    mw = AuthMiddleware(settings)
    update = _group_update("سلام", uid=333)
    update.message = SimpleNamespace(reply_text=lambda *a, **k: (_ for _ in ()).throw(AssertionError("نباید در گروه پیام داد")))
    with pytest.raises(ApplicationHandlerStop):
        await mw(update, None)
