"""Inline assistant: instant results + async full answers via chosen inline result."""
from __future__ import annotations

import asyncio
import logging
import os
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputTextMessageContent,
)

from agenttg.agent import Deps
from agenttg.telegram.auth import is_admin

logger = logging.getLogger(__name__)


def _article(title: str, text: str, description: str = "", reply_markup=None, result_id: str | None = None) -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=result_id or uuid4().hex,
        title=title,
        description=description or text[:90],
        input_message_content=InputTextMessageContent(message_text=text),
        reply_markup=reply_markup,
    )


async def _fast_llm_answer(text: str, settings) -> str:
    model = ChatOpenAI(
        model=settings.models.inline_model,
        base_url=settings.models.numes_base_url,
        api_key=os.environ.get("NUMES_API_KEY") or "local-no-key",
        max_retries=0,
        use_responses_api=False,
        timeout=25,
        max_tokens=300,
    )
    response = await model.ainvoke(
        [
            SystemMessage(
                "تو یک دستیار فارسی سریع و دقیق هستی. پاسخ را کوتاه، مفید و استاندارد فارسی بده. "
                "اگر سؤال به اطلاعات لحظه ای/وب نیاز دارد، بگو کاربر همان را در خود ربات بپرسد."
            ),
            HumanMessage(text),
        ]
    )
    return (response.content or "").strip() or "جوابی ساخته نشد."


async def _compute_inline(deps: Deps, job_id: str, user_id: int, text: str) -> None:
    job = deps.user_state.setdefault(user_id, {}).setdefault("inline_jobs", {}).setdefault(
        job_id, {"query": text, "result": None, "status": "pending"}
    )
    try:
        job["result"] = await _fast_llm_answer(text, deps.settings)
        job["status"] = "done"
    except Exception as exc:
        logger.warning("inline background answer failed: %s", exc)
        job["result"] = "⚠️ نتوانستم جواب بسازم. لطفاً همان سؤال را در خود ربات بپرس."
        job["status"] = "error"


def _docs_article() -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=uuid4().hex,
        title="جستجو در اسناد من",
        description="سند بفرست یا از اسناد قبلی سؤال بپرس",
        input_message_content=InputTextMessageContent(message_text="📚 جستجو در اسناد"),
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 ارسال سند", callback_data="docs:upload")]]),
    )


def _upload_article() -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=uuid4().hex,
        title="📤 ارسال سند (جستجو در اسناد)",
        description="اگر سند داری، آن را بفرست و از آن سؤال بپرس",
        input_message_content=InputTextMessageContent(message_text="📚 سندم را میفرستم تا از روی آن جواب بگیری."),
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 ارسال سند", callback_data="docs:upload")]]),
    )


async def on_inline_query(deps: Deps, query, bot) -> None:
    text = (query.query or "").strip()
    logger.info("inline query from %s: %s", query.from_user.id, text[:120])
    if not is_admin(deps.settings, query.from_user.id):
        allowed, retry_after = deps.rate_limiter.check(query.from_user.id)
        if not allowed:
            await bot.answer_inline_query(
                query.id,
                [_article("کمی آرامتر", f"⏳ لطفاً {retry_after} ثانیه بعد دوباره تلاش کن.")],
                cache_time=0,
            )
            return
    if not text:
        await bot.answer_inline_query(
            query.id,
            [
                _article("راهنمای استفاده", "بعد از @FjAgentbot سؤالت را بنویس."),
                _docs_article(),
                _upload_article(),
            ],
            cache_time=0,
        )
        return

    job_id = uuid4().hex[:12]
    deps.user_state.setdefault(query.from_user.id, {}).setdefault("inline_jobs", {})[job_id] = {
        "query": text,
        "result": None,
        "status": "pending",
    }
    asyncio.create_task(_compute_inline(deps, job_id, query.from_user.id, text))
    pending = _article(
        "⏳ پاسخ در حال آمادهسازی",
        "جواب کامل به محض آماده شدن در این پیام نمایش داده میشود.",
        "کلیک کن تا نتیجه اینجا بیاید",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📥 نمایش جواب", callback_data="inline:show")]]),
        result_id=f"inline-{job_id}",
    )
    await bot.answer_inline_query(
        query.id,
        [pending, _article("پرسیدن در ربات", text, "سؤالت را در ربات بپرس"), _docs_article(), _upload_article()],
        cache_time=0,
        is_personal=True,
    )


async def on_chosen_inline_result(deps: Deps, chosen, bot) -> None:
    if not (chosen.result_id or "").startswith("inline-"):
        return
    job_id = chosen.result_id.split("-", 1)[1]
    job = deps.user_state.get(chosen.from_user.id, {}).get("inline_jobs", {}).get(job_id)
    if job is None:
        return
    for _ in range(300):
        if job.get("result") is not None:
            break
        await asyncio.sleep(0.1)
    text = job.get("result") or "⏳ جواب هنوز آماده نشد؛ لطفاً دوباره امتحان کن."
    if len(text) > 3500:
        text = text[:3500] + "…"
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🎛 پنل", callback_data="nav:start")]])
    if getattr(chosen, "inline_message_id", None):
        await bot.edit_message_text(text, inline_message_id=chosen.inline_message_id, reply_markup=markup)
    else:
        await bot.send_message(chosen.from_user.id, text, reply_markup=markup)
