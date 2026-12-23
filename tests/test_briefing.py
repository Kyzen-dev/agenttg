"""Offline tests for the upgraded daily briefing (data, formatting, preferences)."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from telegram.error import BadRequest

from agenttg import briefing
from agenttg.briefing import (
    BriefingPrefs,
    NewsItem,
    brief_market,
    briefing_recipients,
    build_briefing,
    clear_briefing_cache,
    cycle_briefing_city,
    cycle_briefing_news_count,
    load_briefing_prefs,
    parse_feed_items,
    parse_holidays,
    parse_market,
    parse_search_items,
    parse_weather,
    render_news,
    reset_briefing_prefs,
    run_briefing_for_all,
    send_briefing,
    send_briefing_text,
    set_briefing_enabled,
    toggle_briefing_section,
)
from agenttg.reminders import ReminderStore
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import make_deps

TEHRAN = ZoneInfo("Asia/Tehran")
FIXED_NOW = datetime(2026, 12, 23, 9, 30, tzinfo=TEHRAN)  # چهارشنبه ۲ دی ۱۴۰۵


@pytest.fixture(autouse=True)
def _clean_cache():
    clear_briefing_cache()
    yield
    clear_briefing_cache()


WEATHER_PAYLOAD = {
    "current": {"temperature_2m": 2, "weather_code": 2},
    "daily": {
        "temperature_2m_max": [5.5, 7.8],
        "temperature_2m_min": [-1.6, -2.4],
        "precipitation_probability_max": [60, 10],
        "weather_code": [3, 45],
    },
}

MARKET_PAYLOAD = {
    "current": {
        "price_dollar_rl": {"p": "2,895,000", "dp": 0, "dt": ""},
        "price_eur": {"p": "3,107,000", "dp": 0, "dt": ""},
        "geram18": {"p": "250,369,000", "dp": 0, "dt": ""},
        "crypto-bitcoin": {"p": "47118.34", "dp": 2.11, "dt": "high"},
    }
}

HOLIDAY_PAYLOAD = {
    "is_holiday": True,
    "events": [
        {"description": "درگذشت آنتونی فوکر", "is_holiday": False},
        {"description": "ولادت امام علی (ع) و روز پدر", "is_holiday": True},
        {"description": "[ ۱۳ رجب ]", "is_holiday": True},
    ],
}

ZOOMIT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>هوش مصنوعی گامی تازه برداشت &amp; مدل جدید</title>
  <link>https://www.zoomit.ir/ai/123-test</link>
  <description><![CDATA[<p>خلاصهٔ خبر <b>تست</b> &nbsp; دربارهٔ هوش مصنوعی.</p>]]></description>
  <pubDate>Wed, 23 Dec 2026 06:00:00 GMT</pubDate>
</item>
<item>
  <title>خبر غیرمرتبط دربارهٔ فوتبال</title>
  <link>https://www.zoomit.ir/sport/999-football</link>
  <description>هیچ ربطی به فناوری ندارد.</description>
  <pubDate>Wed, 23 Dec 2026 05:00:00 GMT</pubDate>
</item>
<item>
  <title>هوش مصنوعی گامی تازه برداشت &amp; مدل جدید</title>
  <link>https://www.zoomit.ir/ai/123-test</link>
  <description>تکراری</description>
  <pubDate>Wed, 23 Dec 2026 06:00:00 GMT</pubDate>
</item>
</channel></rss>"""

DIGIATO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>عامل‌های هوش مصنوعی متا با یکدیگر صحبت می‌کنند</title>
  <link>https://digiato.com/ai/456-agents</link>
  <description><![CDATA[<p>عامل‌های هوش مصنوعی متا تازه‌ترین قابلیت خود را معرفی کردند. The post عنوان appeared first on دیجیاتو .]]></description>
  <pubDate>Wed, 23 Dec 2026 04:00:00 GMT</pubDate>
</item>
<item>
  <title>تازه‌ترین خبر ChatGPT و OpenAI</title>
  <link>https://digiato.com/ai/457-openai</link>
  <description><![CDATA[<p>OpenAI مدل تازه‌ای معرفی کرد.</p>]]></description>
  <pubDate>Wed, 23 Dec 2026 03:00:00 GMT</pubDate>
</item>
</channel></rss>"""


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=len(self.sent))


def install_fakes(monkeypatch, *, now=FIXED_NOW):
    monkeypatch.setattr(briefing, "_now_tehran", lambda: now)

    async def fake_fetch_json(url, timeout=8.0, params=None):
        if "open-meteo.com" in url:
            return WEATHER_PAYLOAD
        if "tgju.org" in url:
            return MARKET_PAYLOAD
        if "holidayapi.ir" in url:
            if "/1405/10/2" in url:
                return HOLIDAY_PAYLOAD
            return {"is_holiday": False, "events": []}
        raise RuntimeError(f"unexpected json url: {url}")

    async def fake_fetch_text(url, timeout=8.0, params=None):
        if "zoomit.ir/feed" in url:
            return ZOOMIT_XML
        if "digiato.com/feed" in url:
            return DIGIATO_XML
        raise RuntimeError(f"unexpected text url: {url}")

    monkeypatch.setattr(briefing, "_fetch_json", fake_fetch_json)
    monkeypatch.setattr(briefing, "_fetch_text", fake_fetch_text)


async def test_build_briefing_is_complete_polished_and_uses_toman(settings, tmp_path, monkeypatch):
    install_fakes(monkeypatch)
    store = ReminderStore(tmp_path / "r.db")
    await store.setup()
    await store.add(
        111, 111, "جلسهٔ تیم", datetime(2026, 12, 23, 9, 30, tzinfo=TEHRAN).timestamp(), "daily"
    )
    await store.add(
        111, 111, "باشگاه", datetime(2026, 12, 23, 18, 0, tzinfo=TEHRAN).timestamp(), "weekly"
    )
    await store.add(
        111, 111, "کار فردا", datetime(2026, 12, 24, 10, 0, tzinfo=TEHRAN).timestamp()
    )
    deps = make_deps(settings)
    deps.reminders = store

    text = await build_briefing(deps, 111)

    # Header, greeting, Jalali + Gregorian date
    assert "Briefing" in text
    assert "صبح بخیر" in text
    assert "چهارشنبه ۲ دی ۱۴۰۵" in text
    assert "۲۳ دسامبر ۲۰۲۶" in text

    # Official holiday only, without raw date-bracket noise
    assert "ولادت امام علی (ع) و روز پدر" in text
    assert "آنتونی فوکر" not in text
    assert "[ ۱۳ رجب ]" not in text

    # Today's reminders with Tehran time, sorted, recurrence labels; tomorrow excluded
    assert "جلسهٔ تیم" in text and "۰۹:۳۰" in text and "روزانه" in text
    assert "باشگاه" in text and "۱۸:۰۰" in text and "هفتگی" in text
    assert "کار فردا" not in text
    assert text.index("جلسهٔ تیم") < text.index("باشگاه")

    # Weather
    assert "هوای تهران" in text
    assert "نیمه‌ابری" in text
    assert "۲°" in text
    assert "بیشینه ۶°" in text and "کمینه −۲°" in text
    assert "بارش ۶۰٪" in text
    assert "فردا:" in text and "۸°" in text
    assert "چتر یادت نره" in text

    # Market: Rial numbers divided by 10 into Toman, Bitcoin in USD with change
    assert "۲۸۹٬۵۰۰ تومان" in text
    assert "۳۱۰٬۷۰۰ تومان" in text
    assert "۲۵٬۰۳۶٬۹۰۰ تومان" in text
    assert "۴۷٬۱۱۸ دلار" in text
    assert "▲ ۲٫۱٪" in text
    assert "۲٬۸۹۵٬۰۰۰" not in text
    assert "۲۵۰٬۳۶۹٬۰۰۰" not in text
    assert "آخرین نرخ‌ها" in text

    # News: clean anchors, relevant, deduplicated, readable summary without raw URL line
    assert '<a href="https://www.zoomit.ir/ai/123-test">' in text
    assert "هوش مصنوعی گامی تازه برداشت &amp; مدل جدید" in text
    assert '<a href="https://digiato.com/ai/456-agents">' in text
    assert "خبر غیرمرتبط دربارهٔ فوتبال" not in text
    assert text.count('href="https://www.zoomit.ir/ai/123-test"') == 1
    assert "The post" not in text
    assert "&nbsp;" not in text
    assert "زومیت" in text and "دیجیاتو" in text
    assert "https://www.zoomit.ir/ai/123-test\n" not in text


async def test_send_briefing_uses_html_and_action_buttons(settings, tmp_path, monkeypatch):
    install_fakes(monkeypatch)
    deps = make_deps(settings)
    deps.reminders = ReminderStore(tmp_path / "r.db")
    await deps.reminders.setup()
    bot = Bot()

    assert await send_briefing(deps, 111, bot) is True
    chat_id, text, kwargs = bot.sent[0]
    assert chat_id == 111
    assert "Briefing" in text
    assert kwargs.get("parse_mode") == "HTML"
    assert kwargs.get("disable_web_page_preview") is True
    markup = kwargs["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "briefing:refresh" in callbacks
    assert "briefing:settings" in callbacks
    assert "nav:reminders" in callbacks
    assert "nav:start" in callbacks


async def test_section_preferences_control_own_briefing(settings, tmp_path, monkeypatch):
    install_fakes(monkeypatch)
    deps = make_deps(settings)
    deps.reminders = ReminderStore(tmp_path / "r.db")
    await deps.reminders.setup()
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()

    assert (await load_briefing_prefs(deps, 111)) == BriefingPrefs(
        enabled=True,
        sections={"holidays", "reminders", "weather", "market", "news"},
        news_count=4,
        city="tehran",
    )
    await set_briefing_enabled(deps, 111, True)
    for key in ("holidays", "weather", "market", "news"):
        prefs = await toggle_briefing_section(deps, 111, key)
    assert prefs.sections == {"reminders"}
    stored = await deps.settings_store.get(111)
    assert stored["briefing_sections"] == "reminders"

    text = await build_briefing(deps, 111)
    assert "یادآوری‌ای نداری" in text
    assert "هوای تهران" not in text
    assert "بازار" not in text
    assert "اخبار هوش مصنوعی" not in text
    assert "ولادت امام علی" not in text

    # Turning every section off persists as a real empty selection ("none")
    await toggle_briefing_section(deps, 111, "reminders")
    assert (await deps.settings_store.get(111))["briefing_sections"] == "none"
    empty_text = await build_briefing(deps, 111)
    assert "همهٔ بخش‌های Briefing خاموش‌اند" in empty_text

    reset = await reset_briefing_prefs(deps, 111)
    assert reset.sections == {"holidays", "reminders", "weather", "market", "news"}
    assert reset.news_count == 4
    assert reset.city == "tehran"


async def test_news_count_and_city_preferences(settings, tmp_path, monkeypatch):
    seen_urls: list[str] = []

    async def fake_fetch_json(url, timeout=8.0, params=None):
        seen_urls.append(url)
        if "open-meteo.com" in url:
            return WEATHER_PAYLOAD
        if "tgju.org" in url:
            return MARKET_PAYLOAD
        return {"is_holiday": False, "events": []}

    install_fakes(monkeypatch)
    monkeypatch.setattr(briefing, "_now_tehran", lambda: FIXED_NOW)
    monkeypatch.setattr(briefing, "_fetch_json", fake_fetch_json)

    deps = make_deps(settings)
    deps.reminders = ReminderStore(tmp_path / "r.db")
    await deps.reminders.setup()
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()

    await deps.settings_store.set(111, briefing_news_count="2", briefing_city="mashhad")
    prefs = await load_briefing_prefs(deps, 111)
    assert prefs.news_count == 2 and prefs.city == "mashhad"

    text = await build_briefing(deps, 111)
    assert "هوای مشهد" in text
    assert any("latitude=36.2605" in url for url in seen_urls)
    assert text.count("منبع:") == 2

    # Cycles persist and stay in range
    seen_counts = set()
    for _ in range(4):
        p = await cycle_briefing_news_count(deps, 111)
        seen_counts.add(p.news_count)
    assert seen_counts == {2, 3, 4, 5}
    p1 = await cycle_briefing_city(deps, 111)
    p2 = await cycle_briefing_city(deps, 111)
    assert p1.city != p2.city
    assert (await deps.settings_store.get(111))["briefing_city"] == p2.city


async def test_partial_source_failures_do_not_break_briefing(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(briefing, "_now_tehran", lambda: FIXED_NOW)

    async def broken_fetch(url, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(briefing, "_fetch_json", broken_fetch)
    monkeypatch.setattr(briefing, "_fetch_text", broken_fetch)

    class BrokenSearch:
        async def ainvoke(self, args):
            raise RuntimeError("search down")

    monkeypatch.setattr(briefing, "web_search_tool", lambda tools: BrokenSearch())
    deps = make_deps(settings)
    deps.reminders = ReminderStore(tmp_path / "r.db")
    await deps.reminders.setup()

    text = await build_briefing(deps, 111)
    assert "Briefing" in text
    assert "اخبار هوش مصنوعی" in text
    assert "در دسترس نیست" in text
    # Hardcoded holiday table is the fallback when holidayapi.ir is down
    assert "ولادت امام علی (ع) و روز پدر" in text
    # Failed weather/market sections are simply omitted
    assert "هوای تهران" not in text
    assert "بازار" not in text


async def test_legacy_search_fallback_keeps_clean_news_links(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(briefing, "_now_tehran", lambda: FIXED_NOW)

    async def broken_fetch(url, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(briefing, "_fetch_json", broken_fetch)
    monkeypatch.setattr(briefing, "_fetch_text", broken_fetch)

    class FakeSearch:
        async def ainvoke(self, args):
            return (
                "خبر جدید هوش مصنوعی\nhttps://example.com/ai\nتوضیح کوتاه\n---\n"
                "خبر دوم AI\nhttps://example.com/ai2\nتوضیح دوم"
            )

    monkeypatch.setattr(briefing, "web_search_tool", lambda tools: FakeSearch())
    deps = make_deps(settings)
    deps.reminders = ReminderStore(tmp_path / "r.db")
    await deps.reminders.setup()

    text = await build_briefing(deps, 111)
    assert "خبر جدید هوش مصنوعی" in text
    assert '<a href="https://example.com/ai">' in text
    assert "https://example.com/ai\n" not in text


def test_parse_holidays_filters_official_and_bracket_noise():
    assert parse_holidays(HOLIDAY_PAYLOAD) == ["ولادت امام علی (ع) و روز پدر"]
    assert parse_holidays({}) == []


def test_parse_weather_tolerates_missing_fields():
    assert parse_weather({}) is None
    parsed = parse_weather(WEATHER_PAYLOAD)
    assert parsed["temp"] == 2
    assert parsed["max"] == 6 and parsed["min"] == -2
    assert parsed["precip"] == 60
    assert parsed["tomorrow_max"] == 8


def test_parse_market_converts_rial_to_toman_and_formats_change():
    items = parse_market(MARKET_PAYLOAD)
    by_label = {item["label"]: item for item in items}
    assert by_label["دلار"]["value"] == "۲۸۹٬۵۰۰"
    assert by_label["دلار"]["unit"] == "تومان"
    assert by_label["یورو"]["value"] == "۳۱۰٬۷۰۰"
    assert by_label["طلای ۱۸ عیار"]["value"] == "۲۵٬۰۳۶٬۹۰۰"
    assert by_label["بیت‌کوین"]["value"] == "۴۷٬۱۱۸"
    assert by_label["بیت‌کوین"]["unit"] == "دلار"
    assert by_label["بیت‌کوین"]["change"] == "▲ ۲٫۱٪"
    assert by_label["دلار"]["change"] == ""


def test_parse_feed_items_filters_ai_dedupes_and_cleans_text():
    items = parse_feed_items(ZOOMIT_XML, "زومیت")
    assert [item.title for item in items].count("هوش مصنوعی گامی تازه برداشت & مدل جدید") == 1
    assert all("فوتبال" not in item.title for item in items)
    assert items[0].summary == "خلاصهٔ خبر تست دربارهٔ هوش مصنوعی."
    assert items[0].source == "زومیت"

    digiato = parse_feed_items(DIGIATO_XML, "دیجیاتو")
    assert len(digiato) == 2
    assert all("The post" not in item.summary for item in digiato)
    assert any("عامل‌های هوش مصنوعی" in item.title for item in digiato)


def test_parse_search_items_handles_plain_search_output():
    items = parse_search_items("عنوان یک\nhttps://example.com/a\nخلاصه یک\n---\nعنوان دو\nhttps://example.com/b")
    assert [item.title for item in items] == ["عنوان یک", "عنوان دو"]
    assert items[0].url == "https://example.com/a"
    assert "http" not in items[0].summary


def test_render_news_escapes_html_and_hides_raw_urls():
    items = [
        NewsItem(
            title="<b>هوش مصنوعی</b> & تست",
            url="https://example.com/a?x=1&y=2",
            summary="<script>alert(1)</script>",
            source="زومیت",
            published=None,
        )
    ]
    out = render_news(items)
    assert "&lt;b&gt;هوش مصنوعی&lt;/b&gt; &amp; تست" in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert '<a href="https://example.com/a?x=1&amp;y=2">' in out
    assert "<script>" not in out
    assert "\nhttps://example.com" not in out


def test_brief_market_is_compact_and_clear():
    out = brief_market(parse_market(MARKET_PAYLOAD))
    assert "۲۸۹٬۵۰۰ تومان" in out
    assert "۳۱۰٬۷۰۰ تومان" in out
    assert "۲۵٬۰۳۶٬۹۰۰ تومان" in out
    assert "۴۷٬۱۱۸ دلار" in out
    assert out.count("\n") == 4  # heading + 4 items


async def test_run_briefing_for_all_covers_known_users_and_respects_opt_out(settings, tmp_path, monkeypatch):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "s.db")
    await deps.settings_store.setup()
    # کاربر عمومی عادی (پیش‌فرض روشن)
    await deps.settings_store.touch_user(999)
    # کاربری که همهٔ بخش‌ها را خاموش کرده
    await deps.settings_store.set(888, briefing_sections="none")
    await deps.settings_store.touch_user(888)
    # کاربری که ارسال روزانه را خاموش کرده
    await deps.settings_store.set(777, briefing_enabled="off")
    await deps.settings_store.touch_user(777)

    assert {999, 888, 777, 111, 222} <= await briefing_recipients(deps)

    sent_to: list[int] = []

    async def fake_send(d, uid, bot, **kwargs):
        sent_to.append(uid)
        return True

    monkeypatch.setattr(briefing, "send_briefing", fake_send)
    count = await run_briefing_for_all(deps, object())
    assert 999 in sent_to
    assert 888 not in sent_to
    assert 777 not in sent_to
    assert count == len(sent_to)


async def test_send_briefing_text_falls_back_to_plain_text_on_parse_error():
    class StrictBot:
        def __init__(self):
            self.calls = []

        async def send_message(self, chat_id, text, **kwargs):
            self.calls.append((chat_id, text, kwargs))
            if kwargs.get("parse_mode") == "HTML":
                raise BadRequest("Can't parse entities")
            return SimpleNamespace(message_id=1)

    bot = StrictBot()
    assert await send_briefing_text(bot, 111, "<b>Briefing</b> &amp; تست") is True
    assert len(bot.calls) == 2
    chat_id, text, kwargs = bot.calls[1]
    assert chat_id == 111
    assert text == "Briefing & تست"
    assert "parse_mode" not in kwargs
    assert kwargs.get("reply_markup") is not None


async def test_load_prefs_without_store_uses_user_state_and_defaults(settings):
    deps = make_deps(settings)
    deps.user_state[111] = {"briefing_enabled": "off", "briefing_sections": "weather,news"}

    prefs = await load_briefing_prefs(deps, 111)
    assert prefs.enabled is False
    assert prefs.sections == {"weather", "news"}
