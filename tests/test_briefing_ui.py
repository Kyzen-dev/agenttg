"""Callback/UI tests for briefing settings, refresh and panel actions."""
from __future__ import annotations

from types import SimpleNamespace

from telegram.error import BadRequest

from agenttg.telegram.app import _on_callback
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import FakeBot, make_deps


class Query:
    def __init__(self, data):
        self.data = data
        self.answered = False
        self.answer_text = None
        self.edited = None
        self.edits = []
        self.edit_kwargs = []
        self.message = SimpleNamespace(text="متن قبلی")

    async def answer(self, text=None, show_alert=False):
        self.answered = True
        self.answer_text = text

    async def edit_message_text(self, text, reply_markup=None, **kwargs):
        self.edited = text
        self.edits.append(text)
        self.edit_kwargs.append(kwargs)
        self._markup = reply_markup


def _update(query, uid=111):
    return SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=uid),
        effective_chat=SimpleNamespace(id=1, type="private"),
    )


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


async def _deps_with_store(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()
    return deps


async def test_briefing_settings_panel_shows_controls(settings, tmp_path):
    deps = await _deps_with_store(settings, tmp_path)
    query = Query("briefing:settings")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())
    await _on_callback(_update(query), context)

    assert "تنظیمات Briefing" in query.edited
    assert "مناسبت‌ها" in query.edited and "یادآورها" in query.edited
    assert "هوا" in query.edited and "بازار" in query.edited and "اخبار AI" in query.edited
    assert "۴" in query.edited and "تهران" in query.edited
    callbacks = _callbacks(query._markup)
    for expected in (
        "brset:master:off",
        "brset:toggle:holidays",
        "brset:toggle:reminders",
        "brset:toggle:weather",
        "brset:toggle:market",
        "brset:toggle:news",
        "brset:news:next",
        "brset:city:next",
        "brset:preview",
        "brset:reset",
        "nav:settings",
    ):
        assert expected in callbacks


async def test_briefing_settings_callbacks_persist_and_rerender(settings, tmp_path):
    deps = await _deps_with_store(settings, tmp_path)
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())

    query = Query("brset:toggle:weather")
    await _on_callback(_update(query), context)
    stored = await deps.settings_store.get(111)
    assert "weather" not in stored["briefing_sections"].split(",")
    assert "⬜" in query.edited
    assert "برگشت" not in query.edited  # panel stays open, no dead end

    query = Query("brset:news:next")
    await _on_callback(_update(query), context)
    assert (await deps.settings_store.get(111))["briefing_news_count"] == "5"
    assert "۵" in query.edited

    query = Query("brset:city:next")
    await _on_callback(_update(query), context)
    city = (await deps.settings_store.get(111))["briefing_city"]
    assert city == "mashhad"
    assert "مشهد" in query.edited

    query = Query("brset:master:off")
    await _on_callback(_update(query), context)
    assert (await deps.settings_store.get(111))["briefing_enabled"] == "off"
    assert "خاموش" in query.edited

    query = Query("brset:reset")
    await _on_callback(_update(query), context)
    stored = await deps.settings_store.get(111)
    assert stored["briefing_news_count"] == "4"
    assert stored["briefing_city"] == "tehran"
    assert stored["briefing_sections"] == "holidays,reminders,weather,market,news"


async def test_briefing_preview_sends_new_message(settings, tmp_path, monkeypatch):
    deps = await _deps_with_store(settings, tmp_path)
    calls = []

    async def fake_send(d, uid, bot, **kwargs):
        calls.append((uid, kwargs))
        return True

    monkeypatch.setattr("agenttg.telegram.app.send_briefing", fake_send)
    query = Query("brset:preview")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())
    await _on_callback(_update(query), context)
    assert calls and calls[0][0] == 111
    assert "پیش‌نمایش" in query.edited


async def test_briefing_refresh_edits_message_with_html(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)
    calls = []

    async def fake_build(d, uid, *, force_refresh=False):
        calls.append((uid, force_refresh))
        return "<b>Briefing تازه</b>"

    monkeypatch.setattr("agenttg.telegram.app.build_briefing", fake_build)
    query = Query("briefing:refresh")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())
    await _on_callback(_update(query), context)

    assert "⏳" in query.edits[0]
    assert query.edited == "<b>Briefing تازه</b>"
    assert query.edit_kwargs[-1].get("parse_mode") == "HTML"
    assert query.edit_kwargs[-1].get("disable_web_page_preview") is True
    assert calls and calls[0][0] == 111
    assert query.answer_text and "Briefing" in query.answer_text


async def test_briefing_refresh_falls_back_to_plain_text_on_html_error(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)

    async def fake_build(d, uid, *, force_refresh=False):
        return "<b>Briefing تازه</b>"

    monkeypatch.setattr("agenttg.telegram.app.build_briefing", fake_build)

    class StrictQuery(Query):
        def __init__(self, data):
            super().__init__(data)
            self.html_failed = False

        async def edit_message_text(self, text, reply_markup=None, **kwargs):
            if kwargs.get("parse_mode") == "HTML" and "<b>" in text and not self.html_failed:
                self.html_failed = True
                raise BadRequest("Can't parse entities")
            await super().edit_message_text(text, reply_markup=reply_markup, **kwargs)

    query = StrictQuery("briefing:refresh")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())
    await _on_callback(_update(query), context)
    assert query.edited == "Briefing تازه"
    assert query.html_failed is True
    assert query.edit_kwargs[-1] == {}


async def test_nav_briefing_edits_in_place(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)

    async def fake_build(d, uid, *, force_refresh=False):
        return "<b>Briefing امروز</b>"

    monkeypatch.setattr("agenttg.telegram.app.build_briefing", fake_build)
    query = Query("nav:briefing")
    context = SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot())
    await _on_callback(_update(query), context)
    assert query.edited == "<b>Briefing امروز</b>"
    assert query.edit_kwargs[-1].get("parse_mode") == "HTML"
