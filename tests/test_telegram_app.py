from types import SimpleNamespace

from telegram.ext import CommandHandler

from agenttg.telegram.app import build_application, commands_for, initialize_runtime
from tests.test_telegram_handlers import make_deps


def test_build_application_registers_handlers(settings):
    deps = make_deps(settings)
    app = build_application(settings, deps)
    assert -1 in app.handlers
    group0 = app.handlers[0]
    commands = [hd for hd in group0 if isinstance(hd, CommandHandler)]
    assert len(commands) >= 6


def test_commands_for_scopes():
    base = commands_for(False)
    admin = commands_for(True)
    support = commands_for(False, is_support=True)
    assert len(base) == 31
    assert len(admin) == 36
    assert len(support) == 32
    assert ("redeem", "ثبت کد هدیه") in base
    assert ("admin", "پنل مدیریت") in admin
    assert ("admin", "پنل مدیریت") in support
    assert ("payments", "سفارش‌های پرداخت") not in support
    assert ("buy", "خرید اعتبار") in base
    assert ("rates", "نرخ ارز و طلا") in base
    assert ("weather", "هوای شهر") in base
    assert ("news", "اخبار روز") in base
    assert ("payments", "سفارش‌های پرداخت") in admin
    assert ("summary", "خلاصهٔ چت گروه") in base
    assert ("stop", "توقف پاسخ") in base
    assert ("cancel", "لغو عملیات در انتظار") in base
    assert ("youtube", "خلاصهٔ یوتیوب") in base
    assert ("model", "تغییر مدل") in admin


async def test_cmd_stop_sets_flag_and_replies(settings):
    from agenttg.telegram import app as app_module

    deps = make_deps(settings)
    replies = []

    class Msg:
        async def reply_text(self, text, **kw):
            replies.append(text)

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=222, type="private"),
        effective_user=SimpleNamespace(id=222),
        effective_message=Msg(),
        message=Msg(),
    )
    context = SimpleNamespace(bot_data={"deps": deps}, bot=None, args=[])
    await app_module._cmd_stop(update, context)
    assert deps.user_state[222]["stop"] is True
    assert "⛔" in replies[0]


async def test_initialize_runtime_sets_approvals_and_is_idempotent(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings.db.sqlite_path = tmp_path / "core.db"

    class FakeBot:
        def __init__(self):
            self.command_calls = 0

        async def set_my_commands(self, commands, scope=None):
            self.command_calls += 1

        async def set_chat_menu_button(self, menu_button=None):
            return None

    bot = FakeBot()
    app = SimpleNamespace(bot_data={"settings": deps.settings, "deps": deps}, bot=bot)
    await initialize_runtime(app)
    assert "approvals" in app.bot_data
    assert "journal" in app.bot_data
    first_calls = bot.command_calls
    await initialize_runtime(app)
    assert bot.command_calls == first_calls  # idempotent
