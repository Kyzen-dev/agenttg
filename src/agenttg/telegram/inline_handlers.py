"""Inline assistant: lazy answers (computed on selection) + inline image generation.

Inline queries arrive on nearly every keystroke, so no LLM/image work is started until the
user actually selects a result. Completed text answers are cached per user for a short TTL.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputMediaPhoto,
    InputTextMessageContent,
)

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError
from agenttg.images.prompt_engineering import engineer_image_prompt
from agenttg.models_registry import build_utility_model
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import panel_keyboard
from agenttg.usage import UsageCallback

logger = logging.getLogger(__name__)

MAX_INLINE_JOBS = 20
INLINE_JOB_TTL = 1800.0  # 30 minutes
MAX_INLINE_INFLIGHT = 5
MAX_INLINE_QUERY_CHARS = 600
INLINE_IMAGE_PROMPT_MAX_CHARS = 300
INLINE_RESULT_MAX_CHARS = 3500
FAST_INLINE_MAX_TOKENS = 220

_INLINE_IMAGE_KEYWORDS = r"(?:عکس|تصویر|نقاشی|بکش|image|img|draw|photo)"
_IMAGE_BARE_RE = re.compile(rf"^\s*{_INLINE_IMAGE_KEYWORDS}\s*[:：-]?\s*$", re.IGNORECASE)
_IMAGE_PREFIX_RE = re.compile(
    rf"^\s*{_INLINE_IMAGE_KEYWORDS}(?:\s*[:：-]\s*|\s+)(.+)$", re.IGNORECASE | re.DOTALL
)

INLINE_SYSTEM = (
    "دستیار فارسی؛ پاسخ کوتاه، دقیق و مرتب بده. "
    "اگر به وب/اطلاعات لحظه‌ای نیاز بود، بگو در ربات بپرسد."
)


def _normalize_query(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _preview(text: str, limit: int = 90) -> str:
    return _normalize_query(text)[:limit]


def _truncate(text: str, limit: int = INLINE_RESULT_MAX_CHARS) -> str:
    value = str(text or "")
    if len(value) > limit:
        return value[:limit] + "…"
    return value


def parse_inline_image_prompt(text: str) -> str | None:
    """Return image prompt for image requests, '' for a bare image command, None otherwise."""
    stripped = (text or "").strip()
    if _IMAGE_BARE_RE.fullmatch(stripped):
        return ""
    match = _IMAGE_PREFIX_RE.match(stripped)
    if not match:
        return None
    return match.group(1).strip()[:INLINE_IMAGE_PROMPT_MAX_CHARS].strip()


def _prune_jobs(jobs: dict, now: float | None = None) -> None:
    now = time.time() if now is None else now
    for job_id in list(jobs):
        job = jobs.get(job_id) or {}
        created = job.get("created_at")
        if isinstance(created, (int, float)) and now - created > INLINE_JOB_TTL:
            jobs.pop(job_id, None)
    while len(jobs) > MAX_INLINE_JOBS:
        jobs.pop(next(iter(jobs)))


def _job_status(job: dict) -> str:
    status = job.get("status")
    if status:
        return str(status)
    return "done" if job.get("result") is not None else "queued"


def _find_reusable_job(jobs: dict, norm: str, kind: str, now: float) -> tuple[str, dict] | None:
    for job_id, job in reversed(list(jobs.items())):
        if not isinstance(job, dict):
            continue
        if (job.get("kind") or "text") != kind:
            continue
        job_norm = job.get("query_norm") or _normalize_query(
            job.get("prompt") if kind == "image" else job.get("query", "")
        )
        if job_norm != norm:
            continue
        status = _job_status(job)
        if kind == "text" and status == "done" and job.get("result"):
            job["created_at"] = now  # refresh cache lifetime on reuse
            return job_id, job
        if status in ("queued", "pending") and job.get("result") is None:
            return job_id, job
    return None


def _create_job(
    jobs: dict, text: str, kind: str, norm: str, *, prompt: str | None = None
) -> tuple[str, dict]:
    job_id = uuid4().hex[:12]
    while job_id in jobs:
        job_id = uuid4().hex[:12]
    job = {
        "query": text,
        "query_norm": norm,
        "kind": kind,
        "result": None,
        "status": "queued",
        "created_at": time.time(),
    }
    if kind == "image":
        job["prompt"] = prompt or ""
    jobs[job_id] = job
    return job_id, job


async def _answer(bot, query_id: str, results, **kwargs) -> None:
    """Stale queries / Telegram hiccups must not reach the global error handler."""
    try:
        await bot.answer_inline_query(query_id, results, **kwargs)
    except Exception as exc:
        logger.warning("answer_inline_query failed: %s", exc)


def _quick_inline_topic(text: str) -> str | None:
    """Quick live-data topics for inline mode (answer immediately, no LLM/chosen feedback needed)."""
    normalized = _normalize_query(text)
    if not normalized or len(normalized) > 45:
        return None
    low = normalized.lower()
    if any(word in normalized for word in ("عکس", "تصویر", "نقاشی")):
        return None
    if any(k in normalized for k in ("بیت‌کوین", "بیتکوین", "بیت کوین", "رمزارز")) or re.search(
        r"\b(bitcoin|btc)\b", low
    ):
        return "crypto"
    if any(k in normalized for k in ("دلار", "یورو", "طلا", "نرخ ارز", "قیمت ارز")):
        return "market"
    if re.search(r"(هوا|دما|باران|برف)", normalized):
        return "weather"
    if re.fullmatch(
        r"(اخبار|خبرهای)\s*(ai|هوش مصنوعی|فناوری|تکنولوژی|ایران|جهان|روز)?", low
    ):
        if "هوش مصنوعی" in normalized or low.endswith("ai"):
            return "ai_news"
        if "فناوری" in normalized or "تکنولوژی" in normalized:
            return "tech_news"
        return "world_news"
    return None


async def quick_inline_answer(deps: Deps, text: str) -> str | None:
    """پاسخ فوری از منابع زنده (ارز/طلا، هوا، اخبار) برای حالت inline."""
    topic = _quick_inline_topic(text)
    if topic is None:
        return None
    from agenttg.telegram import research_handlers as rh

    try:
        return await asyncio.wait_for(
            rh.direct_research_answer(deps, _normalize_query(text), topic), timeout=5.0
        )
    except Exception as exc:
        logger.debug("quick inline answer failed: %s", exc)
        return None


def _article(
    title: str,
    text: str,
    description: str = "",
    reply_markup=None,
    result_id: str | None = None,
) -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=result_id or uuid4().hex,
        title=title,
        description=description or text[:90],
        input_message_content=InputTextMessageContent(message_text=text),
        reply_markup=reply_markup,
    )


def _inline_messages(text: str):
    return [SystemMessage(INLINE_SYSTEM), HumanMessage(text)]


def _response_text(response) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, str):
                parts.append(block)
        content = "".join(parts)
    return str(content or "").strip()


async def _invoke_inline_model(model, messages, callbacks=None):
    if callbacks:
        return await model.ainvoke(messages, config={"callbacks": callbacks})
    return await model.ainvoke(messages)


async def _fast_llm_answer(text: str, settings, callbacks=None) -> str:
    try:
        model = ChatOpenAI(
            model=settings.models.inline_model,
            base_url=settings.models.numes_base_url,
            api_key=os.environ.get("NUMES_API_KEY") or "local-no-key",
            max_retries=0,
            use_responses_api=False,
            timeout=25,
            max_tokens=FAST_INLINE_MAX_TOKENS,
        )
        response = await _invoke_inline_model(model, _inline_messages(text), callbacks)
    except Exception as exc:
        # Capacity/429 on the fast model must not kill inline mode.
        logger.warning("fast inline model failed (%s); trying the fallback chain", exc)
        fallback = build_utility_model(settings)
        response = await _invoke_inline_model(fallback, _inline_messages(text), callbacks)
    return _response_text(response) or "جوابی ساخته نشد."


def _usage_callbacks(deps: Deps, user_id: int):
    usage_store = getattr(deps, "usage_store", None)
    if usage_store is None:
        return None
    return [
        UsageCallback(
            usage_store,
            user_id,
            getattr(deps.settings.models, "pricing", None) or None,
        )
    ]


async def _compute_inline(deps: Deps, job_id: str, user_id: int, text: str) -> None:
    job = deps.user_state.setdefault(user_id, {}).setdefault("inline_jobs", {}).setdefault(
        job_id, {"query": text, "result": None, "status": "pending"}
    )
    try:
        job["result"] = await _fast_llm_answer(
            text, deps.settings, callbacks=_usage_callbacks(deps, user_id)
        )
        job["status"] = "done"
    except Exception as exc:
        logger.warning("inline background answer failed: %s", exc)
        job["result"] = "⚠️ نتوانستم جواب بسازم. لطفاً همان سؤال را در خود ربات بپرس."
        job["status"] = "error"


async def _ensure_compute(deps: Deps, job_id: str, user_id: int, job: dict):
    """Start (or return) the lazy text computation task for a selected inline job."""
    if job.get("result") is not None:
        return None
    existing = deps.inline_tasks.get(job_id)
    if existing is not None and not existing.done():
        return existing
    if deps.inline_inflight >= MAX_INLINE_INFLIGHT:
        job["result"] = "⏳ الان چند درخواست هم‌زمان در حال پردازش است؛ چند ثانیه بعد دوباره تلاش کن."
        job["status"] = "error"
        return None
    if not is_admin(deps.settings, user_id) and not deps.settings.bot.unlimited:
        allowed, retry_after = deps.rate_limiter.check(user_id)
        if not allowed:
            job["result"] = (
                f"⏳ کمی آرام‌تر! لطفاً {retry_after} ثانیه بعد دوباره تلاش کن."
            )
            job["status"] = "error"
            return None
    job["kind"] = job.get("kind") or "text"
    job["status"] = "pending"
    deps.inline_inflight += 1
    task = asyncio.create_task(_compute_inline(deps, job_id, user_id, job.get("query", "")))
    deps.inline_tasks[job_id] = task

    def _done(_task) -> None:
        deps.inline_inflight = max(0, deps.inline_inflight - 1)
        if deps.inline_tasks.get(job_id) is _task:
            deps.inline_tasks.pop(job_id, None)

    task.add_done_callback(_done)
    return task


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
        input_message_content=InputTextMessageContent(message_text="📚 سندم را می‌فرستم تا از روی آن جواب بگیری."),
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 ارسال سند", callback_data="docs:upload")]]),
    )


def _ask_in_bot_article(text: str) -> InlineQueryResultArticle:
    return _article("پرسیدن در ربات", text, "سؤالت را در خود ربات کامل‌تر بپرس")


async def on_inline_query(deps: Deps, query, bot) -> None:
    text = _normalize_query(query.query)
    uid = query.from_user.id
    logger.info("inline query from %s: %s", uid, text[:120])
    if not is_admin(deps.settings, uid) and not deps.settings.bot.unlimited:
        allowed, retry_after = deps.rate_limiter.peek(uid)
        if not allowed:
            await _answer(
                bot,
                query.id,
                [
                    _article(
                        "کمی آرام‌تر",
                        f"⏳ لطفاً {retry_after} ثانیه بعد دوباره تلاش کن.",
                    )
                ],
                cache_time=0,
                is_personal=True,
            )
            return
    if not text:
        username = (getattr(bot, "username", None) or "").lstrip("@")
        hint = (
            f"بعد از @{username} سؤالت را بنویس یا با «عکس ...» تصویر بساز."
            if username
            else "نام همین ربات را در حالت inline انتخاب کن و سؤالت را بنویس."
        )
        await _answer(
            bot,
            query.id,
            [
                _article("راهنمای استفاده", hint),
                _docs_article(),
                _upload_article(),
            ],
            cache_time=0,
        )
        return

    if len(text) > MAX_INLINE_QUERY_CHARS:
        await _answer(
            bot,
            query.id,
            [
                _article(
                    "سؤال طولانی است",
                    f"حداکثر {MAX_INLINE_QUERY_CHARS} کاراکتر در حالت inline پشتیبانی می‌شود؛ "
                    "سؤال کوتاه‌تری بنویس یا آن را در خود ربات بپرس.",
                ),
                _ask_in_bot_article(text[:200]),
                _docs_article(),
                _upload_article(),
            ],
            cache_time=0,
            is_personal=True,
        )
        return

    username = getattr(bot, "username", None)
    image_prompt = parse_inline_image_prompt(text)
    if image_prompt is not None:
        if not deps.settings.tools.image_enabled:
            await _answer(
                bot,
                query.id,
                [
                    _article(
                        "🎨 تولید تصویر غیرفعال است",
                        "تولید تصویر در این نسخه فعال نیست؛ می‌توانی سؤالت را به‌صورت متنی بپرسی.",
                        "پرسیدن متنی در ربات",
                    ),
                    _ask_in_bot_article(text),
                    _docs_article(),
                    _upload_article(),
                ],
                cache_time=0,
                is_personal=True,
            )
            return
        if not image_prompt:
            await _answer(
                bot,
                query.id,
                [
                    _article(
                        "🖼 ساخت تصویر در حالت inline",
                        "بعد از «عکس» توصیف تصویر را بنویس؛ مثال: عکس گربهٔ نارنجی روی مبل",
                        "مثال: عکس گربه روی مبل",
                    ),
                    _docs_article(),
                    _upload_article(),
                ],
                cache_time=0,
                is_personal=True,
            )
            return
        kind = "image"
        norm = _normalize_query(image_prompt)
    else:
        kind = "text"
        norm = _normalize_query(text)

    if kind == "text":
        quick_answer = await quick_inline_answer(deps, text)
        if quick_answer:
            quick_id = f"inline-quick-{uuid4().hex[:8]}"
            ready = _article(
                "✅ پاسخ آماده",
                _truncate(quick_answer),
                _preview(quick_answer),
                reply_markup=panel_keyboard(username),
                result_id=quick_id,
            )
            await _answer(
                bot,
                query.id,
                [ready, _ask_in_bot_article(text), _docs_article(), _upload_article()],
                cache_time=0,
                is_personal=True,
            )
            return

    jobs = deps.user_state.setdefault(uid, {}).setdefault("inline_jobs", {})
    now = time.time()
    _prune_jobs(jobs, now)
    reusable = _find_reusable_job(jobs, norm, kind, now)
    if reusable is not None:
        job_id, job = reusable
    else:
        job_id, job = _create_job(
            jobs, text, kind, norm, prompt=image_prompt if kind == "image" else None
        )
        _prune_jobs(jobs, now)

    if kind == "image":
        pending = _article(
            f"🖼 ساخت تصویر: {image_prompt[:55]}",
            f"⏳ در حال ساخت تصویر «{image_prompt[:80]}»…",
            "انتخاب کن تا تصویر ساخته شود (۱ اعتبار؛ در همین پیام یا چت خصوصی ربات)",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⏳ وضعیت ساخت", callback_data=f"inline:show:{job_id}")]]
            ),
            result_id=f"inline-{job_id}",
        )
        await _answer(
            bot,
            query.id,
            [pending, _docs_article(), _upload_article()],
            cache_time=0,
            is_personal=True,
        )
        return

    if _job_status(job) == "done" and job.get("result"):
        answer = _truncate(job["result"])
        ready = _article(
            "✅ پاسخ آماده",
            answer,
            _preview(job["result"]),
            reply_markup=panel_keyboard(username),
            result_id=f"inline-{job_id}",
        )
        await _answer(
            bot,
            query.id,
            [ready, _ask_in_bot_article(text), _docs_article(), _upload_article()],
            cache_time=0,
            is_personal=True,
        )
        return

    pending = _article(
        "⏳ پاسخ در حال آماده‌سازی",
        "جواب کامل با زدن دکمهٔ «📥 نمایش جواب» در همین پیام نمایش داده می‌شود.",
        "برای دریافت جواب روی «نمایش جواب» بزن",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("📥 نمایش جواب", callback_data=f"inline:show:{job_id}")]]
        ),
        result_id=f"inline-{job_id}",
    )
    await _answer(
        bot,
        query.id,
        [pending, _ask_in_bot_article(text), _docs_article(), _upload_article()],
        cache_time=0,
        is_personal=True,
    )


async def _answer_callback(query, text: str | None = None, show_alert: bool = False) -> None:
    answer = getattr(query, "answer", None)
    if not callable(answer):
        return
    try:
        if text is None:
            await answer()
        else:
            await answer(text, show_alert=show_alert)
    except Exception as exc:
        logger.debug("inline callback answer failed: %s", exc)


async def _edit_inline_message(
    bot, inline_message_id: str | None, user_id: int, text: str, markup, *,
    log_label: str = "inline edit",
) -> None:
    text = _truncate(text)
    kwargs = {"reply_markup": markup} if markup is not None else {}
    if inline_message_id:
        try:
            await bot.edit_message_text(text, inline_message_id=inline_message_id, **kwargs)
            return
        except Exception as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.warning("%s failed, sending a new message: %s", log_label, exc)
    try:
        await bot.send_message(user_id, text, **kwargs)
    except Exception as exc:
        logger.warning("%s fallback send failed: %s", log_label, exc)


async def on_inline_show(deps: Deps, job_id: str, user_id: int, query, bot) -> None:
    """دکمهٔ «نمایش جواب/وضعیت» روی پیام inline.

    این مسیر عمداً به رویداد chosen_inline_result وابسته نیست؛ چون Telegram به‌صورت
    پیش‌فرض بازخورد انتخاب inline را نمی‌فرستد. با کلیک روی دکمه، محاسبه شروع/ادامه
    پیدا می‌کند و همان پیام inline ویرایش می‌شود.
    """
    job = deps.user_state.get(user_id, {}).get("inline_jobs", {}).get(job_id)
    if job is None:
        await _answer_callback(query, "این درخواست پیدا نشد؛ دوباره در حالت inline بپرس.", True)
        return
    markup = panel_keyboard(getattr(bot, "username", None))
    inline_message_id = getattr(query, "inline_message_id", None)

    if (job.get("kind") or "text") == "image":
        if job.get("delivery") == "inline" and job.get("result"):
            await _answer_callback(query, job.get("result") or "تصویر در همین پیام نمایش داده شد.")
            return
        status = _job_status(job)
        if status in ("queued", "pending") or (
            job.get("result") is None and status != "error"
        ):
            await _answer_callback(query, "⏳ در حال ساخت تصویر…")
            task = await _start_inline_image(deps, job_id, user_id, job, inline_message_id, bot)
            if task is not None:
                try:
                    await task
                except Exception as exc:
                    logger.debug("inline image task failed: %s", exc)
            if job.get("delivery") == "inline":
                return
        text = job.get("result") or "⚠️ ساخت تصویر ناموفق بود؛ کمی بعد دوباره تلاش کن."
        if job.get("delivery") == "failed":
            await _answer_callback(query, "⚠️ ارسال تصویر ممکن نشد؛ ابتدا ربات را باز کن و /start بزن.", True)
        await _edit_inline_message(
            bot, inline_message_id, user_id, text, markup, log_label="inline image show"
        )
        return

    text = job.get("result")
    if text is None:
        await _answer_callback(query, "⏳ در حال آماده‌سازی جواب…")
        task = await _ensure_compute(deps, job_id, user_id, job)
        if task is not None:
            try:
                await task
            except Exception as exc:
                logger.debug("inline compute task failed: %s", exc)
        text = job.get("result") or "⚠️ نتوانستم جواب بسازم. لطفاً همان سؤال را در خود ربات بپرس."
    text = _truncate(text)
    await _edit_inline_message(
        bot, inline_message_id, user_id, text, markup, log_label="inline show"
    )


async def _enhance_inline_image_prompt(prompt: str, settings) -> str:
    """Compact prompt engineering with cache; failure falls back to the raw prompt."""
    try:
        engineered = await engineer_image_prompt(
            prompt, genre="cinematic", light="golden", aspect="1:1", settings=settings
        )
    except Exception:
        engineered = ""
    return (engineered or prompt.strip())[:360]


async def _compute_inline_image(
    deps: Deps,
    job_id: str,
    user_id: int,
    job: dict,
    inline_message_id: str | None,
    bot,
) -> None:
    prompt = job.get("prompt") or job.get("query") or ""
    charged = False
    delivered = False
    try:
        settings = deps.settings
        exempt = settings.bot.unlimited or is_admin(settings, user_id)
        if not exempt:
            allowed, retry_after = deps.cost_limiter.check(user_id)
            if not allowed:
                job["result"] = (
                    f"⏳ سهمیهٔ تصویر فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن."
                )
                job["status"] = "error"
                return
            credits = getattr(deps, "credits", None)
            if credits is not None:
                if not await credits.spend(user_id, 1, "inline_image"):
                    job["result"] = (
                        "⭐ اعتبار کافی نیست. در ربات /buy را بزن یا /balance را ببین."
                    )
                    job["status"] = "error"
                    return
                charged = True
        image_prompt = await _enhance_inline_image_prompt(prompt, settings)
        images = await ImageClient(settings).generate(
            image_prompt, settings.models.image_model, "1024x1024", n=1
        )
        png = images[0] if images else b""
        if not png:
            raise ImageError("تصویری تولید نشد.")
        assets = getattr(deps, "image_assets", None)
        if assets is not None:
            try:
                saved = await assets.add(user_id, png, prompt, "cinematic", "golden", "1:1", "inline")
                if isinstance(saved, dict) and saved.get("id"):
                    job["asset_id"] = saved["id"]
            except Exception as exc:
                logger.warning("inline image asset save failed: %s", exc)
        job["inline_message_id"] = inline_message_id
        caption = f"🖼 {prompt[:120]}"
        markup = panel_keyboard(getattr(bot, "username", None))
        if inline_message_id and callable(getattr(bot, "edit_message_media", None)):
            try:
                await bot.edit_message_media(
                    media=InputMediaPhoto(media=BytesIO(png), caption=caption),
                    inline_message_id=inline_message_id,
                    reply_markup=markup,
                )
                delivered = True
                job["delivery"] = "inline"
                job["result"] = "✅ تصویر ساخته شد."
                job["status"] = "done"
                return
            except Exception as exc:
                logger.debug("inline image media edit failed: %s", exc)
        try:
            await bot.send_photo(user_id, BytesIO(png), caption=caption)
        except Exception as exc:
            logger.warning("inline image send_photo failed: %s", exc)
            job["delivery"] = "failed"
            job["result"] = (
                "⚠️ تصویر ساخته شد ولی ارسال آن ممکن نشد؛ ابتدا ربات را باز کن و /start را بزن، "
                "سپس دوباره تلاش کن."
            )
            job["status"] = "error"
            return
        delivered = True
        job["delivery"] = "dm"
        job["result"] = "✅ تصویر ساخته شد و در چت خصوصی ربات ارسال شد."
        job["status"] = "done"
    except Exception as exc:
        if isinstance(exc, ImageError):
            reason = str(exc)
        else:
            logger.warning("inline image generation failed: %s", exc)
            reason = "ساخت تصویر ناموفق بود؛ کمی بعد دوباره تلاش کن."
        job["result"] = reason if "⚠️" in reason else f"⚠️ {reason}"
        job["status"] = "error"
    finally:
        if charged and not delivered:
            credits = getattr(deps, "credits", None)
            if credits is not None:
                try:
                    await credits.add(user_id, 1, "refund:inline_image")
                except Exception as exc:
                    logger.warning("inline image refund failed: %s", exc)


async def _start_inline_image(
    deps: Deps, job_id: str, user_id: int, job: dict, inline_message_id: str | None, bot
):
    existing = deps.inline_tasks.get(job_id)
    if existing is not None and not existing.done():
        return existing
    if deps.inline_inflight >= MAX_INLINE_INFLIGHT:
        job["result"] = "⏳ الان چند درخواست هم‌زمان در حال پردازش است؛ چند ثانیه بعد دوباره تلاش کن."
        job["status"] = "error"
        return None
    job["status"] = "pending"
    deps.inline_inflight += 1
    task = asyncio.create_task(
        _compute_inline_image(deps, job_id, user_id, job, inline_message_id, bot)
    )
    deps.inline_tasks[job_id] = task

    def _done(_task) -> None:
        deps.inline_inflight = max(0, deps.inline_inflight - 1)
        if deps.inline_tasks.get(job_id) is _task:
            deps.inline_tasks.pop(job_id, None)

    task.add_done_callback(_done)
    return task


async def _load_inline_image_asset(deps: Deps, user_id: int, job: dict) -> bytes:
    assets = getattr(deps, "image_assets", None)
    asset_id = job.get("asset_id")
    if assets is None or not asset_id:
        return b""
    try:
        asset = await assets.get(user_id, asset_id)
        if asset and asset.get("path"):
            return await asyncio.to_thread(Path(asset["path"]).read_bytes)
    except Exception as exc:
        logger.debug("inline image asset load failed: %s", exc)
    return b""


async def _edit_duplicate_inline_image(
    deps: Deps,
    user_id: int,
    job: dict,
    inline_message_id: str | None,
    bot,
    markup,
) -> None:
    if not inline_message_id or inline_message_id == job.get("inline_message_id"):
        return
    if callable(getattr(bot, "edit_message_media", None)):
        png = await _load_inline_image_asset(deps, user_id, job)
        if png:
            prompt = job.get("prompt") or job.get("query") or ""
            try:
                await bot.edit_message_media(
                    media=InputMediaPhoto(media=BytesIO(png), caption=f"🖼 {prompt[:120]}"),
                    inline_message_id=inline_message_id,
                    reply_markup=markup,
                )
                return
            except Exception as exc:
                logger.debug("duplicate inline image media edit failed: %s", exc)
    await _edit_inline_message(
        bot,
        inline_message_id,
        user_id,
        "✅ تصویر ساخته شد؛ در پیام اول همین انتخاب نمایش داده شده است.",
        markup,
        log_label="duplicate chosen image",
    )


async def _chosen_image(deps: Deps, job_id: str, user_id: int, job: dict, chosen, bot) -> None:
    inline_message_id = getattr(chosen, "inline_message_id", None)
    markup = panel_keyboard(getattr(bot, "username", None))
    status = _job_status(job)
    if status == "done" and job.get("result"):
        if job.get("delivery") == "inline":
            await _edit_duplicate_inline_image(deps, user_id, job, inline_message_id, bot, markup)
            return
        await _edit_inline_message(
            bot, inline_message_id, user_id, job["result"], markup, log_label="chosen image"
        )
        return
    if status == "error" and job.get("result"):
        await _edit_inline_message(
            bot, inline_message_id, user_id, job["result"], markup, log_label="chosen image"
        )
        return
    task = deps.inline_tasks.get(job_id)
    if task is None or task.done():
        if job.get("result") is not None:
            pass
        else:
            task = await _start_inline_image(
                deps, job_id, user_id, job, inline_message_id, bot
            )
    if task is not None:
        try:
            await task
        except Exception as exc:
            logger.debug("inline image task failed: %s", exc)
    if job.get("delivery") == "inline":
        # Another chosen update may have been waiting on the same task; update its message too.
        await _edit_duplicate_inline_image(deps, user_id, job, inline_message_id, bot, markup)
        return
    text = job.get("result") or "⚠️ ساخت تصویر ناموفق بود؛ کمی بعد دوباره تلاش کن."
    await _edit_inline_message(
        bot, inline_message_id, user_id, text, markup, log_label="chosen image"
    )


async def on_chosen_inline_result(deps: Deps, chosen, bot) -> None:
    if not (chosen.result_id or "").startswith("inline-"):
        return
    job_id = chosen.result_id.split("-", 1)[1]
    if job_id.startswith("quick-"):
        return  # پاسخ فوری از قبل کامل در پیام inline قرار گرفته است
    user_id = chosen.from_user.id
    jobs = deps.user_state.setdefault(user_id, {}).setdefault("inline_jobs", {})
    _prune_jobs(jobs)
    job = jobs.get(job_id)
    if job is None:
        # Bot restart / expired job: rebuild from the chosen query instead of leaving a dead message.
        query_text = _normalize_query(getattr(chosen, "query", "") or "")
        if not query_text:
            await _edit_inline_message(
                bot,
                getattr(chosen, "inline_message_id", None),
                user_id,
                "⚠️ این درخواست منقضی شده؛ دوباره در حالت inline بپرس.",
                panel_keyboard(getattr(bot, "username", None)),
                log_label="chosen missing job",
            )
            return
        image_prompt = parse_inline_image_prompt(query_text)
        if image_prompt is not None:
            if not deps.settings.tools.image_enabled:
                await _edit_inline_message(
                    bot,
                    getattr(chosen, "inline_message_id", None),
                    user_id,
                    "🎨 تولید تصویر فعلاً غیرفعال است.",
                    panel_keyboard(getattr(bot, "username", None)),
                    log_label="chosen image disabled",
                )
                return
            if not image_prompt:
                await _edit_inline_message(
                    bot,
                    getattr(chosen, "inline_message_id", None),
                    user_id,
                    "🖼 بعد از «عکس» توصیف تصویر را بنویس؛ مثال: عکس گربه روی مبل",
                    panel_keyboard(getattr(bot, "username", None)),
                    log_label="chosen image empty",
                )
                return
            job_id, job = _create_job(
                jobs,
                query_text,
                "image",
                _normalize_query(image_prompt),
                prompt=image_prompt,
            )
        else:
            job_id, job = _create_job(jobs, query_text, "text", _normalize_query(query_text))
        _prune_jobs(jobs)

    if (job.get("kind") or "text") == "image":
        await _chosen_image(deps, job_id, user_id, job, chosen, bot)
        return

    task = await _ensure_compute(deps, job_id, user_id, job)
    if task is not None:
        try:
            await task
        except Exception as exc:
            logger.debug("inline compute task failed: %s", exc)
    text = job.get("result") or "⚠️ نتوانستم جواب بسازم. لطفاً همان سؤال را در خود ربات بپرس."
    await _edit_inline_message(
        bot,
        getattr(chosen, "inline_message_id", None),
        user_id,
        text,
        panel_keyboard(getattr(bot, "username", None)),
        log_label="chosen inline",
    )
