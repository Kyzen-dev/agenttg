"""Group chat summary (/summary) over the local journal."""
from types import SimpleNamespace

from agenttg.telegram import app as app_module
from agenttg.telegram.summary_handlers import (
    format_journal_lines,
    on_summary,
    parse_range,
    summarize_rows,
)
from tests.test_telegram_handlers import make_deps


class FakeJournal:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def search(self, chat_id, query="", hours=24, limit=20):
        self.calls.append((chat_id, hours, limit))
        return self.rows


class FakeModel:
    def __init__(self, content="خلاصهٔ نهایی گروه", fail=False):
        self.content = content
        self.fail = fail
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        if self.fail:
            raise RuntimeError("model down")
        return SimpleNamespace(content=self.content)


def test_parse_range_variants():
    assert parse_range(None) == (24, "۲۴ ساعت اخیر")
    assert parse_range("24h") == (24, "۲۴ ساعت اخیر")
    assert parse_range("7d") == (168, "۷ روز اخیر")
    assert parse_range("6") == (6, "۶ ساعت اخیر")
    assert parse_range("48h") == (48, "۴۸ ساعت اخیر")
    assert parse_range("0h") is None
    assert parse_range("9999h") is None
    assert parse_range("abc") is None


def test_format_journal_lines_skips_empty_and_orders():
    rows = [
        {"user_name": "سارا", "text": "پیام دوم", "ts": 20},
        {"user_name": "علی", "text": "پیام اول", "ts": 10},
        {"user_name": "علی", "text": "   ", "ts": 15},
    ]
    lines = format_journal_lines(rows)
    assert lines[0] == "[علی] پیام اول"
    assert lines[1] == "[سارا] پیام دوم"
    assert len(lines) == 2


async def test_summarize_rows_with_model():
    rows = [
        {"user_name": "علی", "text": "فردا جلسه داریم", "ts": 10},
        {"user_name": "سارا", "text": "ساعت ۱۰", "ts": 20},
    ]
    model = FakeModel()
    result = await summarize_rows(SimpleNamespace(), rows, range_label="۲۴ ساعت اخیر", model=model)
    assert "خلاصهٔ نهایی گروه" in result
    assert "۲۴ ساعت اخیر" in result
    assert "[علی] فردا جلسه داریم" in model.messages[1].content


async def test_summarize_rows_fallback_on_model_error():
    rows = [{"user_name": "علی", "text": "پیام مهم", "ts": 10}]
    result = await summarize_rows(
        SimpleNamespace(), rows, range_label="۲۴ ساعت اخیر", model=FakeModel(fail=True)
    )
    assert "⚠️" in result
    assert "پیام مهم" in result


async def test_on_summary_uses_journal_range(settings):
    deps = make_deps(settings)
    deps.journal = FakeJournal([{"user_name": "علی", "text": "سلام", "ts": 10}])
    result = await on_summary(deps, -100, "7d", 222, model=FakeModel())
    assert deps.journal.calls == [(-100, 168, 200)]
    assert "خلاصهٔ نهایی گروه" in result
    assert "۷ روز اخیر" in result


async def test_on_summary_empty_journal(settings):
    deps = make_deps(settings)
    deps.journal = FakeJournal([])
    result = await on_summary(deps, -100, "24h", 222, model=FakeModel())
    assert "پیامی" in result
    assert "ثبت نشده" in result


async def test_on_summary_invalid_range(settings):
    deps = make_deps(settings)
    deps.journal = FakeJournal([])
    result = await on_summary(deps, -100, "bad", 222, model=FakeModel())
    assert "⚠️" in result
    assert deps.journal.calls == []


def test_summary_command_registered():
    names = [c for c, _ in app_module.BASE_COMMANDS]
    assert "summary" in names


async def test_cmd_summary_private_chat_refuses():
    replies = []

    class Msg:
        async def reply_text(self, text, **kw):
            replies.append(text)

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=5, type="private"),
        effective_user=SimpleNamespace(id=222),
        message=Msg(),
    )
    context = SimpleNamespace(bot_data={"deps": None}, bot=None, args=[])
    await app_module._cmd_summary(update, context)
    assert "گروه" in replies[0]


async def test_cmd_summary_group_calls_handler(settings, monkeypatch):
    deps = make_deps(settings)
    deps.journal = FakeJournal([])
    calls = []

    async def fake_on_summary(deps_arg, chat_id, arg, user_id):
        calls.append((chat_id, arg, user_id))
        return "📋 خلاصه"

    monkeypatch.setattr(app_module, "on_summary", fake_on_summary)
    replies = []

    class Msg:
        async def reply_text(self, text, **kw):
            replies.append(text)

    class Bot:
        async def send_chat_action(self, chat_id, action, **kw):
            return None

        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(status="administrator")

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=-100, type="supergroup"),
        effective_user=SimpleNamespace(id=222),
        message=Msg(),
    )
    context = SimpleNamespace(bot_data={"deps": deps}, bot=Bot(), args=["6h"])
    await app_module._cmd_summary(update, context)
    assert calls == [(-100, "6h", 222)]
    assert replies == ["📋 خلاصه"]


async def test_cmd_summary_group_non_admin_denied(settings, monkeypatch):
    deps = make_deps(settings)
    deps.journal = FakeJournal([])
    called = []

    async def fake_on_summary(*args, **kwargs):
        called.append(True)
        return "should not happen"

    monkeypatch.setattr(app_module, "on_summary", fake_on_summary)
    replies = []

    class Msg:
        async def reply_text(self, text, **kw):
            replies.append(text)

    class Bot:
        async def send_chat_action(self, chat_id, action, **kw):
            return None

        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(status="member")

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=-100, type="supergroup"),
        effective_user=SimpleNamespace(id=222),
        message=Msg(),
    )
    context = SimpleNamespace(bot_data={"deps": deps}, bot=Bot(), args=[])
    await app_module._cmd_summary(update, context)
    assert called == []
    assert "فقط ادمین" in replies[0]


async def test_cmd_summary_group_owner_allowed_without_lookup(settings, monkeypatch):
    deps = make_deps(settings)
    deps.journal = FakeJournal([])
    calls = []

    async def fake_on_summary(deps_arg, chat_id, arg, user_id):
        calls.append((chat_id, arg, user_id))
        return "📋 خلاصه مالک"

    monkeypatch.setattr(app_module, "on_summary", fake_on_summary)
    replies = []

    class Msg:
        async def reply_text(self, text, **kw):
            replies.append(text)

    class Bot:
        async def send_chat_action(self, chat_id, action, **kw):
            return None

        async def get_chat_member(self, chat_id, user_id):
            raise AssertionError("owner should not trigger membership lookup")

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=-100, type="supergroup"),
        effective_user=SimpleNamespace(id=111),
        message=Msg(),
    )
    context = SimpleNamespace(bot_data={"deps": deps}, bot=Bot(), args=[])
    await app_module._cmd_summary(update, context)
    assert calls == [(-100, None, 111)]
    assert replies == ["📋 خلاصه مالک"]
