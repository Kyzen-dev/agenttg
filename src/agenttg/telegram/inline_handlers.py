"""Inline assistant: answer @FjAgentbot <question> in any chat."""
from __future__ import annotations

import logging
from uuid import uuid4

import asyncio
from telegram import InlineQueryResultArticle, InputTextMessageContent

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
            )],
            cache_time=0,
        )
        return
    try:
        result = await asyncio.wait_for(
            deps.graph.ainvoke(
                {"messages": [("user", text)]},
                config={"configurable": {"thread_id": f"inline-{query.from_user.id}"}},
                context={
                    "user_id": query.from_user.id,
                    "chat_id": query.from_user.id,
                    "reminder_store": deps.reminders,
                },
            ),
            timeout=8.5,  # تلگرام برای inline timeout دارد؛ نباید بیش از ~۱۰ ثانیه صبر کرد
        )
        answer = result["messages"][-1].content
        if isinstance(answer, list):
            answer = "".join(b.get("text", "") for b in answer if isinstance(b, dict))
        if len(answer) > 3500:
            answer = answer[:3500] + "…"
        await bot.answer_inline_query(query.id, [_article("پاسخ دستیار", answer)], cache_time=0)
    except asyncio.TimeoutError:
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
