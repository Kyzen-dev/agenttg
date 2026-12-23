from types import SimpleNamespace

from agenttg.telegram import research_handlers as rh
from tests.test_telegram_handlers import FakeBot, make_deps


class FakeModel:
    def __init__(self, chunks=("پاسخ ", "نهایی")):
        self.chunks = chunks
        self.calls = []

    async def astream(self, messages, config=None):
        self.calls.append((messages, config))
        for chunk in self.chunks:
            yield SimpleNamespace(content=chunk)


async def test_research_streams_summary_with_search_results(settings, monkeypatch):
    deps = make_deps(settings)
    bot = FakeBot()
    seen = {}

    async def fake_search(deps_, prompt):
        seen["prompt"] = prompt
        return "خبر تازه\nhttps://news.example/1\nخلاصه"

    def fake_build(deps_, fast):
        seen["fast"] = fast
        return model

    model = FakeModel()
    monkeypatch.setattr(rh, "_run_search", fake_search)
    monkeypatch.setattr(rh, "_build_research_model", fake_build)
    result = await rh.on_research(deps, 1, 111, "خبر امروز", bot, fast=True)
    assert result == "پاسخ نهایی"
    assert seen == {"prompt": "خبر امروز", "fast": True}
    assert bot.sent[0][1].startswith("⏳")
    assert bot.edits[-1][0] == "پاسخ نهایی"
    messages = model.calls[0][0]
    assert "https://news.example/1" in messages[0][1]
    assert deps.user_state[1]["last_user_text"] == "خبر امروز"


async def test_research_handles_unavailable_search_with_disclaimer(settings, monkeypatch):
    deps = make_deps(settings)
    bot = FakeBot()
    model = FakeModel(("پاسخ ", "عمومی"))

    async def fake_search(deps_, prompt):
        return rh._UNAVAILABLE

    monkeypatch.setattr(rh, "_run_search", fake_search)
    monkeypatch.setattr(rh, "_build_research_model", lambda deps_, fast: model)
    result = await rh.on_research(deps, 1, 111, "قیمت لحظه‌ای", bot, fast=False)
    assert result == "پاسخ عمومی"
    system = model.calls[0][0][0][1]
    assert "جستجوی زنده" in system
    assert "در دسترس نبود" in system


async def test_research_model_failure_shows_friendly_error(settings, monkeypatch):
    deps = make_deps(settings)
    bot = FakeBot()

    class FailingModel:
        async def astream(self, messages, config=None):
            raise RuntimeError("provider down")
            yield  # pragma: no cover

    async def fake_search(deps_, prompt):
        return "نتیجه\nhttps://example.com\nخلاصه"

    monkeypatch.setattr(rh, "_run_search", fake_search)
    monkeypatch.setattr(rh, "_build_research_model", lambda deps_, fast: FailingModel())
    result = await rh.on_research(deps, 1, 111, "خبر", bot, fast=True)
    assert result is None
    assert any("⚠️" in text for _, text, _ in bot.sent)
    markup = bot.sent[-1][2]
    assert any(btn.callback_data == "retry:last" for row in markup.inline_keyboard for btn in row)
