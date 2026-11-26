from telegram.ext import CommandHandler

from agenttg.telegram.app import build_application, commands_for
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
    assert len(base) == 5
    assert len(admin) == 7
    assert ("model", "تغییر مدل") in admin
