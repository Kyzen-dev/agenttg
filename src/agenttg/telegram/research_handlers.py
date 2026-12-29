"""Quick research presets: direct live search + one-shot streamed summary."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime

from agenttg import briefing
from agenttg.agent import Deps
from agenttg.briefing import CITIES, TEHRAN_TZ
from agenttg.models_registry import build_model_for_spec
from agenttg.streaming import ResponseStreamer
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import back_markup_for, chat_nav_keyboard, retry_keyboard, stop_keyboard
from agenttg.tools.web_search import _UNAVAILABLE, web_search_tool
from agenttg.usage import UsageCallback

logger = logging.getLogger(__name__)

_fa = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

RESEARCH_SYSTEM_PROMPT = (
    "تو دستیار تحقیق سریع فارسی هستی. فقط بر اساس نتایج جستجوی زیر پاسخ بده.\n"
    "- پاسخ کوتاه، دقیق و خوانا با تیتر یا فهرست کوتاه بنویس.\n"
    "- برای هر مورد مهم منبع/لینک را ذکر کن.\n"
    "- اگر نتایج برای پاسخ کافی یا تازه نبود، صادقانه بگو و حدس نزن.\n"
    "- تاریخ‌ها و اعداد را همان‌طور که در منابع آمده بیاور.\n\n"
    "نتایج جستجو:\n{search_results}"
)

RESEARCH_UNAVAILABLE_PROMPT = (
    "تو دستیار تحقیق سریع فارسی هستی. جستجوی زندهٔ اینترنت در حال حاضر در دسترس نبود.\n"
    "- پاسخ کوتاه و مفید از دانش عمومی بده.\n"
    "- صریح بگو که اطلاعات لحظه‌ای/به‌روز در دسترس نیست و برای قیمت یا خبر فوری به منبع معتبر مراجعه شود.\n"
    "- حدس نزن و عدد جعلی نساز."
)


def _weather_city_key(text: str) -> str:
    """تشخیص شهر از متن؛ اگر شهر شناخته‌شده‌ای نبود، تهران."""
    raw = text or ""
    for key, (label, _, _) in CITIES.items():
        if label and label in raw:
            return key
        if re.search(rf"(?<![A-Za-z]){re.escape(key)}(?![A-Za-z])", raw, re.IGNORECASE):
            return key
    return "tehran"


def detect_research_topic(prompt: str) -> str | None:
    """تشخیص موضوع‌های دارای منبع دادهٔ مستقیم برای دکمه‌های تحقیق سریع.

    خروجی: weather | crypto | market | ai_news | tech_news | world_news یا None
    """
    text = (prompt or "").strip()
    if not text:
        return None
    low = text.lower()
    if "هوا" in text and not any(word in text for word in ("عکس", "تصویر")):
        return "weather"
    if any(k in text for k in ("بیت‌کوین", "بیتکوین", "بیت کوین", "رمزارز", "ارز دیجیتال")) or re.search(
        r"\b(bitcoin|btc)\b", low
    ):
        return "crypto"
    if any(k in text for k in ("دلار", "یورو", "طلای ۱۸", "طلا", "نرخ ارز", "قیمت ارز")):
        return "market"
    if any(k in text for k in ("اخبار هوش مصنوعی", "هوش مصنوعی امروز", "اخبار ai")) or re.search(
        r"اخبار\s+ai", low
    ):
        return "ai_news"
    if any(k in text for k in ("فناوری", "گجت", "تکنولوژی")):
        return "tech_news"
    if any(k in text for k in ("اخبار روز", "اخبار ایران", "اخبار جهان", "اخبار مهم")):
        return "world_news"
    return None


def _news_header(title: str) -> list[str]:
    return [f"{title} — به‌روزرسانی زنده", ""]


def _render_news_plain(items: list[briefing.NewsItem], title: str, limit: int = 5) -> str:
    if not items:
        return ""
    lines = _news_header(title)
    for index, item in enumerate(items[:limit], 1):
        lines.append(f"{index}.".translate(_fa) + f" {item.title.strip()}")
        if item.source:
            lines.append(f"   منبع: {item.source}")
        if item.url.startswith(("http://", "https://")):
            lines.append(f"   {item.url}")
        lines.append("")
    now = briefing._fa_time(datetime.now(TEHRAN_TZ))
    lines.append(f"⏱ {now} به وقت تهران")
    return "\n".join(lines).strip()


async def _direct_market_answer(topic: str) -> str:
    items = await briefing.get_market_items()
    if topic == "crypto":
        selected = [item for item in items if item.get("key") == "crypto-bitcoin"]
        title = "₿ بیت‌کوین — نرخ زنده"
    else:
        wanted = ("price_dollar_rl", "price_eur", "geram18")
        selected = [item for item in items if item.get("key") in wanted]
        title = "💱 ارز و طلا — نرخ‌های زنده"
    if not selected:
        raise RuntimeError("market items unavailable")
    lines = [title, ""]
    for item in selected:
        line = f"{item['emoji']} {item['label']}: {item['value']} {item['unit']}"
        if item.get("change"):
            line += f"  {item['change']}"
        lines.append(line)
    now = briefing._fa_time(datetime.now(TEHRAN_TZ))
    lines += ["", f"⏱ {now} به وقت تهران · منبع: TGJU (tgju.org)"]
    return "\n".join(lines)


async def _direct_weather_answer(prompt: str) -> str:
    city_key = _weather_city_key(prompt)
    info = await briefing._fetch_weather(city_key)
    city_label = CITIES.get(city_key, CITIES["tehran"])[0]
    emoji, description = briefing._weather_info(info.get("code", 0))
    lines = [
        f"🌤 هوای {city_label} — به‌روزرسانی زنده",
        "",
        f"{emoji} {briefing._fmt_temp(info.get('temp'))} · {description}",
    ]
    details = []
    if info.get("max") is not None:
        details.append(f"بیشینه {briefing._fmt_temp(info['max'])}")
    if info.get("min") is not None:
        details.append(f"کمینه {briefing._fmt_temp(info['min'])}")
    if info.get("precip") is not None:
        details.append(f"بارش {briefing._fa_digits(info['precip'])}٪")
    if details:
        lines.append(" · ".join(details))
    if info.get("tomorrow_max") is not None:
        t_emoji, _ = briefing._weather_info(info.get("tomorrow_code") or 0)
        tomorrow = f"فردا: {t_emoji} {briefing._fmt_temp(info['tomorrow_max'])}"
        if info.get("tomorrow_min") is not None:
            tomorrow += f" / {briefing._fmt_temp(info['tomorrow_min'])}"
        lines.append(tomorrow)
    lines.append(briefing._weather_advice(info))
    now = briefing._fa_time(datetime.now(TEHRAN_TZ))
    lines += ["", f"⏱ {now} به وقت تهران · منبع: Open-Meteo"]
    return "\n".join(lines)


async def _load_topic_news(topic: str) -> list[briefing.NewsItem]:
    if topic == "ai_news":
        return await briefing._fetch_news_items()

    if topic == "tech_news":

        async def load_tech() -> list[briefing.NewsItem]:
            results = await asyncio.gather(
                *(
                    briefing._fetch_text(url, timeout=7.0)
                    for url, _ in briefing.FEEDS
                ),
                return_exceptions=True,
            )
            collected: list[briefing.NewsItem] = []
            for (url, name), result in zip(briefing.FEEDS, results, strict=True):
                if isinstance(result, Exception):
                    logger.debug("research feed %s failed: %s", url, result)
                    continue
                collected.extend(
                    briefing.parse_feed_items(str(result), name, require_ai=False)
                )
            if collected:
                return collected
            xml = await briefing._fetch_text(
                "https://news.google.com/rss/search",
                timeout=7.0,
                params={"q": "فناوری when:2d", "hl": "fa", "gl": "IR", "ceid": "IR:fa"},
            )
            items = briefing.parse_feed_items(xml, "Google News", require_ai=False)
            if not items:
                raise RuntimeError("no technology news source returned items")
            return items

        return await briefing._cached("research:tech_news", 600, load_tech)

    if topic == "world_news":
        sources = (
            ("https://feeds.bbci.co.uk/persian/rss.xml", "BBC فارسی"),
            ("https://www.irna.ir/rss", "ایرنا"),
        )

        async def load_world() -> list[briefing.NewsItem]:
            results = await asyncio.gather(
                *(briefing._fetch_text(url, timeout=7.0) for url, _ in sources),
                return_exceptions=True,
            )
            collected: list[briefing.NewsItem] = []
            for (url, name), result in zip(sources, results, strict=True):
                if isinstance(result, Exception):
                    logger.debug("research news feed %s failed: %s", url, result)
                    continue
                collected.extend(
                    briefing.parse_feed_items(str(result), name, require_ai=False)
                )
            if collected:
                return collected
            xml = await briefing._fetch_text(
                "https://news.google.com/rss/search",
                timeout=7.0,
                params={"q": "اخبار ایران when:1d", "hl": "fa", "gl": "IR", "ceid": "IR:fa"},
            )
            items = briefing.parse_feed_items(xml, "Google News", require_ai=False)
            if not items:
                raise RuntimeError("no world news source returned items")
            return items

        return await briefing._cached("research:world_news", 600, load_world)

    raise ValueError(f"unknown news topic: {topic}")


async def _direct_news_answer(topic: str) -> str:
    titles = {
        "ai_news": "🤖 اخبار هوش مصنوعی",
        "tech_news": "📱 فناوری و گجت‌های تازه",
        "world_news": "🌍 اخبار ایران و جهان",
    }
    items = await _load_topic_news(topic)
    selected = briefing._select_news(items, 5)
    text = _render_news_plain(selected, titles[topic], limit=5)
    if not text:
        raise RuntimeError("no news items")
    return text


async def direct_research_answer(deps: Deps, prompt: str, topic: str | None = None) -> str | None:
    """پاسخ مستقیم و بی‌توهم از منابع زنده برای موضوع‌های پشتیبانی‌شده؛ None یعنی نیاز به جستجوی عمومی."""
    topic = topic or detect_research_topic(prompt)
    if topic is None:
        return None
    try:
        if topic == "weather":
            return await _direct_weather_answer(prompt)
        if topic in ("market", "crypto"):
            return await _direct_market_answer(topic)
        if topic in ("ai_news", "tech_news", "world_news"):
            return await _direct_news_answer(topic)
    except Exception as exc:
        logger.warning("direct research source failed for %s: %s", topic, exc)
        return None
    return None


async def _run_search(deps: Deps, prompt: str) -> str:
    tool = web_search_tool(deps.settings.tools)
    return await tool.ainvoke({"query": prompt, "max_results": 3})


def _build_research_model(deps: Deps, fast: bool):
    spec = deps.settings.models.utility if fast else deps.settings.models.main
    return build_model_for_spec(deps.settings, spec)


def _system_prompt(search_results: str) -> str:
    if not search_results or search_results.strip() == _UNAVAILABLE or "جستجو در دسترس نبود" in search_results:
        return RESEARCH_UNAVAILABLE_PROMPT
    return RESEARCH_SYSTEM_PROMPT.format(search_results=search_results[:5000])


async def on_research(
    deps: Deps, chat_id: int, user_id: int, prompt: str, bot, *, fast: bool = False
) -> str | None:
    """جستجوی زنده و خلاصهٔ کوتاه با مدل (بدون حلقهٔ ابزار) برای دکمه‌های تحقیق سریع."""
    lock = deps.lock_for(chat_id)
    if lock.locked():
        await bot.send_message(
            chat_id,
            "⏳ پاسخ پیام قبلی در حال آماده شدن است. لطفاً چند لحظه صبر کن.",
            reply_markup=back_markup_for(chat_id),
        )
        return None
    if not is_admin(deps.settings, user_id) and not deps.settings.bot.unlimited:
        allowed, retry_after = deps.rate_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ کمی آرام‌تر! لطفاً {retry_after} ثانیه بعد دوباره بفرست.",
                reply_markup=back_markup_for(chat_id),
            )
            return None
    try:
        model = _build_research_model(deps, fast)
    except Exception as exc:
        logger.warning("research model unavailable: %s", exc)
        model = None

    async with lock:
        state = deps.user_state.setdefault(chat_id, {})
        state["stop"] = False
        state["last_user_text"] = prompt
        state["feedback_done"] = False
        streamer = ResponseStreamer(
            bot,
            chat_id,
            use_draft=bool(getattr(deps.settings.bot, "stream_draft", False) and chat_id > 0),
        )
        await streamer.start(reply_markup=stop_keyboard())
        try:
            await streamer.update("🔍 در حال جستجوی منابع زنده…", force=True)
            direct_text = await direct_research_answer(deps, prompt)
            if state.get("stop"):
                await streamer.cancel(reply_markup=chat_nav_keyboard() if chat_id > 0 else None)
                return None
            nav_markup = chat_nav_keyboard() if chat_id > 0 else None
            if direct_text:
                await streamer.finish(direct_text, reply_markup=nav_markup)
                state.pop("last_failed_text", None)
                return direct_text
            try:
                search_results = await _run_search(deps, prompt)
            except Exception as exc:
                logger.warning("research search failed: %s", exc)
                search_results = _UNAVAILABLE
            if state.get("stop"):
                await streamer.cancel(reply_markup=chat_nav_keyboard() if chat_id > 0 else None)
                return None
            if model is None:
                await streamer.finish(
                    "⚠️ مدل پاسخ‌گویی موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره تلاش کن.",
                    reply_markup=retry_keyboard(),
                )
                return None
            await streamer.update("✍️ در حال جمع‌بندی پاسخ از منابع…", force=True)
            messages = [("system", _system_prompt(search_results)), ("human", prompt)]
            config = {}
            if deps.usage_store is not None:
                config["callbacks"] = [
                    UsageCallback(
                        deps.usage_store,
                        user_id,
                        getattr(deps.settings.models, "pricing", None) or None,
                    )
                ]
            final_text = ""
            async for chunk in model.astream(messages, config=config or None):
                if state.get("stop"):
                    await streamer.cancel(reply_markup=chat_nav_keyboard() if chat_id > 0 else None)
                    return None
                content = getattr(chunk, "content", "")
                if isinstance(content, list):
                    content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                if content:
                    final_text += content
                    await streamer.update(final_text)
            await streamer.finish(final_text, reply_markup=nav_markup)
            state.pop("last_failed_text", None)
            return final_text
        except Exception:
            logger.exception("research failed for chat %s", chat_id)
            state["last_failed_text"] = prompt
            await bot.send_message(
                chat_id,
                "⚠️ سرویس موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره امتحان کنید.",
                reply_markup=retry_keyboard(),
            )
            return None
        finally:
            state.pop("stop", None)
