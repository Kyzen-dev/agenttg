"""Research presets answer directly from live sources (no LLM hallucination)."""
from __future__ import annotations

from agenttg import briefing
from agenttg.telegram import app as app_module
from agenttg.telegram import research_handlers as rh
from tests.test_telegram_handlers import FakeBot, make_deps


def test_detect_research_topic_presets():
    assert (
        rh.detect_research_topic(
            "قیمت لحظه‌ای دلار، یورو و طلای ۱۸ عیار در ایران امروز چقدر است؟"
        )
        == "market"
    )
    assert (
        rh.detect_research_topic(
            "قیمت امروز بیت‌کوین و وضعیت کلی بازار رمزارزها را با درصد تغییر بگو."
        )
        == "crypto"
    )
    assert (
        rh.detect_research_topic("وضعیت هوای تهران امروز و فردا را بگو.") == "weather"
    )
    assert (
        rh.detect_research_topic(
            "آخرین اخبار هوش مصنوعی امروز را با منبع و لینک بگو."
        )
        == "ai_news"
    )
    assert (
        rh.detect_research_topic(
            "تازه‌ترین اخبار فناوری و گجت‌های امروز را با منبع و لینک خلاصه کن."
        )
        == "tech_news"
    )
    assert (
        rh.detect_research_topic(
            "مهم‌ترین اخبار ایران و جهان امروز را در چند تیتر کوتاه بگو."
        )
        == "world_news"
    )
    assert rh.detect_research_topic("معنی زندگی چیست؟") is None


def _market_items():
    return [
        {
            "key": "price_dollar_rl",
            "label": "دلار",
            "emoji": "💵",
            "value": "۹۸٬۵۰۰",
            "unit": "تومان",
            "change": "+۰.۵٪",
        },
        {
            "key": "price_eur",
            "label": "یورو",
            "emoji": "💶",
            "value": "۱۰۶٬۰۰۰",
            "unit": "تومان",
            "change": "",
        },
        {
            "key": "geram18",
            "label": "طلای ۱۸ عیار",
            "emoji": "🪙",
            "value": "۴٬۲۰۰٬۰۰۰",
            "unit": "تومان",
            "change": "",
        },
        {
            "key": "crypto-bitcoin",
            "label": "بیت‌کوین",
            "emoji": "₿",
            "value": "۶۵٬۰۰۰",
            "unit": "دلار",
            "change": "-۱٪",
        },
    ]


async def test_direct_market_and_crypto_answer(settings, monkeypatch):
    deps = make_deps(settings)

    async def fake_market():
        return _market_items()

    monkeypatch.setattr(briefing, "get_market_items", fake_market)
    market = await rh.direct_research_answer(deps, "دلار و طلا امروز")
    assert market is not None
    assert "دلار" in market and "۹۸٬۵۰۰" in market and "یورو" in market
    assert "بیت‌کوین" not in market
    assert "TGJU" in market

    crypto = await rh.direct_research_answer(deps, "قیمت بیت‌کوین امروز")
    assert crypto is not None
    assert "بیت‌کوین" in crypto and "۶۵٬۰۰۰" in crypto
    assert "طلای ۱۸" not in crypto


async def test_direct_weather_answer_uses_requested_city(settings, monkeypatch):
    deps = make_deps(settings)
    seen = {}

    async def fake_weather(city_key, *, force=False):
        seen["city"] = city_key
        return {
            "temp": 18,
            "code": 1,
            "max": 22,
            "min": 11,
            "precip": 55,
            "tomorrow_code": 3,
            "tomorrow_max": 20,
            "tomorrow_min": 10,
        }

    monkeypatch.setattr(briefing, "_fetch_weather", fake_weather)
    answer = await rh.direct_research_answer(deps, "وضعیت هوای شیراز امروز")
    assert seen["city"] == "shiraz"
    assert "شیراز" in answer and "۱۸°" in answer
    assert "چتر" in answer  # precip >= 40 advice
    assert "Open-Meteo" in answer


async def test_direct_news_answer_renders_sources(settings, monkeypatch):
    deps = make_deps(settings)

    async def fake_news(topic):
        return [
            briefing.NewsItem(
                title="خبر تازهٔ هوش مصنوعی",
                url="https://example.com/ai",
                source="Zoomit",
            ),
            briefing.NewsItem(
                title="خبر دوم",
                url="https://example.com/2",
                source="Digiato",
            ),
        ]

    monkeypatch.setattr(rh, "_load_topic_news", fake_news)
    answer = await rh.direct_research_answer(deps, "اخبار هوش مصنوعی امروز")
    assert "خبر تازهٔ هوش مصنوعی" in answer
    assert "https://example.com/ai" in answer
    assert "Zoomit" in answer
    assert "اخبار هوش مصنوعی" in answer


async def test_direct_source_failure_returns_none(settings, monkeypatch):
    deps = make_deps(settings)

    async def broken():
        raise RuntimeError("network down")

    monkeypatch.setattr(briefing, "get_market_items", broken)
    assert await rh.direct_research_answer(deps, "قیمت دلار امروز") is None


async def test_research_direct_path_skips_search_and_llm(settings, monkeypatch):
    deps = make_deps(settings)
    bot = FakeBot()
    calls = []

    class Model:
        def __init__(self):
            self.used = False

        async def astream(self, *args, **kwargs):
            self.used = True
            if False:
                yield None

    model = Model()

    async def fake_direct(deps_, prompt, topic=None):
        calls.append(("direct", prompt, topic))
        return "💱 دلار: ۹۸٬۵۰۰ تومان"

    async def fake_search(deps_, prompt):
        calls.append(("search", prompt))
        return ""

    monkeypatch.setattr(rh, "direct_research_answer", fake_direct)
    monkeypatch.setattr(rh, "_run_search", fake_search)
    monkeypatch.setattr(rh, "_build_research_model", lambda deps_, fast: model)
    result = await rh.on_research(deps, 1, 111, "قیمت دلار امروز", bot)
    assert result == "💱 دلار: ۹۸٬۵۰۰ تومان"
    assert calls and calls[0][0] == "direct"
    assert all(entry[0] != "search" for entry in calls)
    assert model.used is False
    assert bot.edits[-1][0] == result


async def test_live_commands_helper_and_refresh_callbacks(settings, monkeypatch):
    deps = make_deps(settings)
    seen = []

    async def fake_direct(deps_, prompt, topic=None):
        seen.append((prompt, topic))
        return f"متن زنده {topic}"

    monkeypatch.setattr(rh, "direct_research_answer", fake_direct)

    text, markup = await app_module.live_topic_reply(deps, "rates")
    assert text == "متن زنده market"
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "quick:rates" in cbs

    text, markup = await app_module.live_topic_reply(deps, "weather", "شیراز")
    assert text == "متن زنده weather"
    assert seen[-1][1] == "weather" and "شیراز" in seen[-1][0]
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "quick:weather:شیراز" in cbs

    text, markup = await app_module.live_topic_reply(deps, "news", "tech")
    assert text == "متن زنده tech_news"
    assert seen[-1][1] == "tech_news"
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "quick:news:tech" in cbs

    async def failing(deps_, prompt, topic=None):
        return None

    monkeypatch.setattr(rh, "direct_research_answer", failing)
    text, markup = await app_module.live_topic_reply(deps, "rates")
    assert "⚠️" in text
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "quick:rates" in cbs
