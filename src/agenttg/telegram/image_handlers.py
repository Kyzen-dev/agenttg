"""Telegram image handlers + cinematic image studio."""
from __future__ import annotations

from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError
from agenttg.images.prompt_engineering import engineer_image_prompt
from agenttg.telegram.keyboards import back_row
from agenttg.telegram.progress import ProgressCard

GENRES = ["cinematic", "anime", "product", "minimal"]
GENRE_FA = {"cinematic": "سینمایی", "anime": "انیمه", "product": "محصول", "minimal": "مینیمال"}
LIGHTS = ["golden", "neon", "moody"]
LIGHT_FA = {"golden": "نور طلایی", "neon": "نئون", "moody": "نور دراماتیک"}
ASPECTS = ["1:1", "9:16", "16:9"]
SIZES = {"1:1": "1024x1024", "9:16": "1024x1536", "16:9": "1536x1024"}
DEFAULT_STUDIO = {"genre": "cinematic", "light": "golden", "aspect": "1:1", "n": 1}


def _state(deps: Deps, user_id: int) -> dict:
    st = deps.user_state.setdefault(user_id, {})
    st.setdefault("studio", dict(DEFAULT_STUDIO))
    st.setdefault("image_studio", st["studio"])
    return st


def _studio(s: dict) -> dict:
    return {**DEFAULT_STUDIO, **s}


def studio_text(state: dict) -> str:
    s = _studio(state["studio"])
    return (
        "🎬 استودیو تصویر سینمایی\n\n"
        f"ژانر: {GENRE_FA[s['genre']]}\n"
        f"نورپردازی: {LIGHT_FA[s['light']]}\n"
        f"نسبت: {s['aspect']} · تعداد: {s['n']}\n\n"
        "همین تنظیمات را دکمهها تغییر میدهند، سپس «بساز» را بزن و فقط توصیفت را بنویس."
    )


def istudio_text(state: dict) -> str:
    return studio_text({"studio": state})


def studio_keyboard(state: dict) -> InlineKeyboardMarkup:
    s = _studio(state["studio"])
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"ژانر: {GENRE_FA[s['genre']]}", callback_data="studio:genre")],
            [InlineKeyboardButton(f"نور: {LIGHT_FA[s['light']]}", callback_data="studio:light")],
            [InlineKeyboardButton(f"نسبت: {s['aspect']}", callback_data="studio:aspect")],
            [InlineKeyboardButton(f"تعداد: {s['n']}", callback_data="istudio:n")],
            [InlineKeyboardButton("🎬 بساز", callback_data="istudio:generate")],
            [InlineKeyboardButton("🖼 ویرایش عکس من", callback_data="istudio:edit")],
            [InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")],
        ]
    )


def istudio_keyboard(state: dict) -> InlineKeyboardMarkup:
    return studio_keyboard({"studio": state})


async def on_studio(deps: Deps, user_id: int, chat_id: int, bot) -> None:
    state = _state(deps, user_id)
    await bot.send_message(chat_id, studio_text(state), reply_markup=studio_keyboard(state))


def _apply_studio_set(studio: dict, key: str, value: str | None = None) -> None:
    if key in ("n", "istudio:n"):
        studio["n"] = studio.get("n", 1) % 4 + 1
    elif key == "genre":
        studio["genre"] = GENRES[(GENRES.index(studio["genre"]) + 1) % len(GENRES)]
    elif key == "light":
        studio["light"] = LIGHTS[(LIGHTS.index(studio["light"]) + 1) % len(LIGHTS)]
    elif key == "aspect":
        studio["aspect"] = ASPECTS[(ASPECTS.index(studio["aspect"]) + 1) % len(ASPECTS)]
    elif value in GENRES + LIGHTS + ASPECTS:
        if value in GENRES:
            studio["genre"] = value
        elif value in LIGHTS:
            studio["light"] = value
        else:
            studio["aspect"] = value


async def on_studio_set(deps: Deps, user_id: int, key: str, value: str | None, bot) -> None:
    state = _state(deps, user_id)
    studio = state["studio"]
    _apply_studio_set(studio, key, value)
    state["image_studio"] = studio


async def on_istudio_set(deps: Deps, user_id: int, key: str, bot) -> None:
    state = deps.user_state.setdefault(user_id, {})
    studio = state.get("studio") or state.get("image_studio") or dict(DEFAULT_STUDIO)
    _apply_studio_set(studio, key, None)
    state["studio"] = studio
    state["image_studio"] = studio


async def on_studio_generate(deps: Deps, user_id: int, bot) -> None:
    state = _state(deps, user_id)
    state["awaiting_image"] = True
    state.pop("awaiting_tts", None)
    state["image_engineered"] = True


async def on_istudio_generate(deps: Deps, user_id: int, bot) -> None:
    await on_studio_generate(deps, user_id, bot)


def _enhance(prompt: str, genre: str, light: str) -> str:
    return f"{prompt.strip()} — {GENRE_FA[genre]}، {LIGHT_FA[light]}، جزئیات بالا، ترکیب حرفه ای"


async def _enhance_prompt(prompt: str, genre: str, light: str, aspect: str, settings) -> str:
    engineered = await engineer_image_prompt(prompt, genre=genre, light=light, aspect=aspect, settings=settings)
    return engineered or _enhance(prompt, genre, light)


async def on_image_edit_request(deps: Deps, user_id: int, bot) -> None:
    deps.user_state.setdefault(user_id, {})["awaiting_image_edit"] = True


def _back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([back_row()])


def _credit_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⭐ خرید اعتبار", callback_data="nav:economy")],
            back_row(),
        ]
    )


def _result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔁 دوباره", callback_data="istudio:generate"), InlineKeyboardButton("🎛 استودیو", callback_data="studio:open")],
            back_row(),
        ]
    )


async def on_image_edit(deps: Deps, user_id: int, chat_id: int, image: bytes, prompt: str, bot) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(
            chat_id, "🖼 عکست را همراه با یک جمله بفرست تا بدانم چطور ویرایش کنم.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.tools.image_enabled:
        await bot.send_message(
            chat_id, "🎨 تولید تصویر در این نسخه غیرفعال است.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ سهمیهٔ تصویر فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
                reply_markup=_back_markup(),
            )
            return
        if deps.credits is not None and not await deps.credits.spend(user_id, 1, "image_edit"):
            await bot.send_message(
                chat_id,
                "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                reply_markup=_credit_markup(),
            )
            return
    studio = _studio(deps.user_state.setdefault(user_id, {}).get("studio", DEFAULT_STUDIO))
    charged = (
        not deps.settings.bot.unlimited
        and user_id not in deps.settings.bot.admin_ids
        and deps.credits is not None
    )
    card = await ProgressCard.start(deps, user_id, chat_id, bot, "🖼 ویرایش عکس", "upload_photo")
    try:
        await card.stage("آمادهسازی عکس", 1)
        images = await ImageClient(deps.settings).edit(
            image,
            prompt,
            deps.settings.models.image_model,
            SIZES[studio["aspect"]],
            studio["n"],
        )
        if card.cancelled():
            await card.failed("ویرایش توسط کاربر لغو شد")
            return
        await card.stage("ارسال نتیجه", 8)
        for i, png in enumerate(images):
            markup = _result_keyboard() if i == len(images) - 1 else None
            await bot.send_photo(
                chat_id,
                BytesIO(png),
                caption=f"🖼 ویرایش: {prompt[:120]}\n{i + 1}/{len(images)}",
                reply_markup=markup,
            )
        await card.done("🖼 ویرایش تمام شد")
    except ImageError as exc:
        if charged:
            await deps.credits.add(user_id, 1, "refund:image_edit")
        await card.failed(str(exc))
    finally:
        if not card.closed:
            await card.failed("ویرایش با خطای غیرمنتظره متوقف شد.")


async def on_pending_image(deps, user_id: int, bot, chat_id: int | None = None) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_image"):
        return False
    prompt = state.pop("image_prompt", "")
    state.pop("awaiting_image", None)
    engineered = state.pop("image_engineered", False)
    studio = _studio(state.get("studio", DEFAULT_STUDIO))
    await on_image(
        deps,
        user_id,
        chat_id or user_id,
        prompt,
        bot,
        genre=studio["genre"],
        light=studio["light"],
        aspect=studio["aspect"],
        n=studio["n"],
        engineer=engineered,
    )
    return True


async def on_image(
    deps: Deps,
    user_id: int,
    chat_id: int,
    prompt: str,
    bot,
    genre: str = "cinematic",
    light: str = "golden",
    aspect: str = "1:1",
    n: int = 1,
    engineer: bool = False,
) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(chat_id, "🎬 توصیف تصویر را بفرست تا بسازم.", reply_markup=_back_markup())
        return
    if not deps.settings.tools.image_enabled:
        await bot.send_message(
            chat_id, "🎨 تولید تصویر در این نسخه غیرفعال است.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ سهمیهٔ تصویر فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
                reply_markup=_back_markup(),
            )
            return
        if deps.credits is not None and not await deps.credits.spend(user_id, 1, "image"):
            await bot.send_message(
                chat_id,
                "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                reply_markup=_credit_markup(),
            )
            return
    genre = genre if genre in GENRES else "cinematic"
    light = light if light in LIGHTS else "golden"
    aspect = aspect if aspect in ASPECTS else "1:1"
    n = max(1, min(n, 4))
    card = await ProgressCard.start(deps, user_id, chat_id, bot, "🎬 ساخت تصویر سینمایی", "upload_photo")
    charged = (
        not deps.settings.bot.unlimited
        and user_id not in deps.settings.bot.admin_ids
        and deps.credits is not None
    )
    try:
        if engineer:
            await card.stage("تقویت پرامپت", 1)
            prompt = await _enhance_prompt(prompt, genre, light, aspect, deps.settings)
        else:
            prompt = _enhance(prompt, genre, light)
        await card.stage(f"ساخت تصویر ۱/{n}", 2)
        try:
            images = await ImageClient(deps.settings).generate(prompt, deps.settings.models.image_model, SIZES[aspect], n=n)
        except TypeError as exc:
            if "unexpected keyword argument 'n'" not in str(exc):
                raise
            images = await ImageClient(deps.settings).generate(prompt, deps.settings.models.image_model, SIZES[aspect])
        if card.cancelled():
            await card.failed("تولید توسط کاربر لغو شد")
            return
        await card.stage("ارسال نتیجه", 8)
        if not isinstance(images, (list, tuple)):
            images = [images]
        for i, png in enumerate(images):
            markup = _result_keyboard() if i == len(images) - 1 else None
            await bot.send_photo(
                chat_id,
                BytesIO(png),
                caption=f"🎬 {prompt[:120]}\n{GENRE_FA[genre]} · {LIGHT_FA[light]} · {aspect} · {i + 1}/{len(images)}",
                reply_markup=markup,
            )
        await card.done("🎬 تصویر آماده شد")
    except ImageError as exc:
        if charged:
            await deps.credits.add(user_id, 1, "refund:image")
        await card.failed(str(exc))
    finally:
        if not card.closed:
            await card.failed("ساخت تصویر با خطای غیرمنتظره متوقف شد.")
