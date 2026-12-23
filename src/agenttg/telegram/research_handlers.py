"""Quick research presets: direct live search + one-shot streamed summary."""
from __future__ import annotations

import logging

from agenttg.agent import Deps
from agenttg.models_registry import build_model_for_spec
from agenttg.streaming import ResponseStreamer
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import back_markup_for, chat_nav_keyboard, retry_keyboard, stop_keyboard
from agenttg.tools.web_search import _UNAVAILABLE, web_search_tool
from agenttg.usage import UsageCallback

logger = logging.getLogger(__name__)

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
            nav_markup = chat_nav_keyboard() if chat_id > 0 else None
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
