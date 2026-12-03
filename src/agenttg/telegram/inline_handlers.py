"""Inline assistant: answer @FjAgentbot <question> in any chat."""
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


def _article(title: str, text: str, description: str = "") -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=uuid4().hex,
        title=title,
        description=description or text[:90],
        input_message_content=InputTextMessageContent(message_text=text),
    )


async def _direct_answer(deps: Deps, text: str, user_id: int) -> str:
    """مسیر سریع inline: فقط مدل، بدون graph و ابزارهای سنگین (به‌منظور timeout تلگرام)."""
    model = ChatOpenAI(
        model=deps.settings.models.inline_model,
        base_url=deps.settings.models.numes_base_url,
        api_key=os.environ.get("NUMES_API_KEY") or "local-no-key",
        max_retries=0,
        use_responses_api=False,
        timeout=8,
        max_tokens=120,
    )
    response = await asyncio.wait_for(
        model.ainvoke(
            [
                SystemMessage(
                    "تو یک دستیار فارسی سریع و دقیق هستی. پاسخ را کوتاه، مفید و استاندارد فارسی بده. "
                    "اگر سؤال به اطلاعات لحظه‌ای/وب نیاز دارد، بگو کاربر همان را در خود ربات بپرسد."
                ),
                HumanMessage(text),
            ]
        ),
        timeout=8.5,
    )
    return response.content


def _docs_article() -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=uuid4().hex,
        title="جستجو در اسناد من",
        description="سند بفرست یا از اسناد قبلی سؤال بپرس",
        input_message_content=InputTextMessageContent(message_text="📚 جستجو در اسناد"),
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("📤 ارسال سند", callback_data="docs:upload")]]
        ),
    )


def _upload_article() -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=uuid4().hex,
        title="📤 ارسال سند (جستجو در اسناد)",
        description="اگر سند داری، آن را بفرست و از آن سؤال بپرس",
        input_message_content=InputTextMessageContent(
            message_text="📚 سندم را میفرستم تا از روی آن جواب بگیری. لطفاً راهنمایی کن."
        ),
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("📤 ارسال سند", callback_data="docs:upload")]]
        ),
    )


async def on_inline_query(deps: Deps, query, bot) -> None:
    text = (query.query or "").strip()
    logger.info("inline query from %s: %s", query.from_user.id, text[:120])
    if not is_admin(deps.settings, query.from_user.id):
        allowed, retry_after = deps.rate_limiter.check(query.from_user.id)
        if not allowed:
            await bot.answer_inline_query(
                query.id,
                [_article("کمی آرام‌تر", f"⏳ لطفاً {retry_after} ثانیه بعد دوباره تلاش کن.")],
                cache_time=0,
            )
            return
    if not text:
        await bot.answer_inline_query(
            query.id,
            [_article(
                "راهنمای استفاده",
                "بعد از @FjAgentbot سؤالت را بنویس؛ مثلاً: @FjAgentbot آخرین خبرهای AI",
                "سؤالت را بپرس",
            ),
            _docs_article(),
            _upload_article(),
            ],
            cache_time=0,
        )
        return
    try:
        answer = await asyncio.wait_for(
            _direct_answer(deps, text, query.from_user.id),
            timeout=9.2,  # تلگرام برای inline timeout دارد؛ نباید بیش از ~۱۰ ثانیه صبر کرد
        )
        if isinstance(answer, list):
            answer = "".join(b.get("text", "") for b in answer if isinstance(b, dict))
        if len(answer) > 3500:
            answer = answer[:3500] + "…"
        await bot.answer_inline_query(query.id, [_article("پاسخ دستیار", answer), _docs_article(), _upload_article()], cache_time=0)
    except TimeoutError:
        await bot.answer_inline_query(
            query.id,
            [_article("پاسخ کندتر از حد معمول", "⏳ تولید پاسخ طول کشید. لطفاً همان سؤال را در خود ربات بپرس تا کامل جواب بگیرم.")],
            cache_time=0,
        )
    except Exception as exc:
        logger.warning("inline query failed: %s", exc)
        await bot.answer_inline_query(
            query.id,
            [_article("خطای موقت", "⚠️ سرویس موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره تلاش کن.")],
            cache_time=0,
        )
