"""Telegram image handlers + cinematic image studio."""
from __future__ import annotations

from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError

GENRES = ["cinematic", "anime", "product", "minimal"]
GENRE_FA = {
    "cinematic": "سینمایی",
    "anime": "انیمه",
    "product": "محصول",
    "minimal": "مینیمال",
}
LIGHTS = ["golden", "neon", "moody"]
LIGHT_FA = {"golden": "نور طلایی", "neon": "نئون", "moody": "نور دراماتیک"}
ASPECTS = ["1:1", "9:16", "16:9"]
SIZES = {"1:1": "512x512", "9:16": "576x1024", "16:9": "1024x576"}
DEFAULT_STUDIO = {"genre": "cinematic", "light": "golden", "aspect": "1:1"}


def _state(deps: Deps, user_id: int) -> dict:
    st = deps.user_state.setdefault(user_id, {})
    st.setdefault("studio", dict(DEFAULT_STUDIO))
    return st


def studio_text(state: dict) -> str:
    s = state["studio"]
    return (
        "🎬 استودیو تصویر سینمایی\n\n"
        f"ژانر: {GENRE_FA[s['genre']]}\n"
        f"نورپردازی: {LIGHT_FA[s['light']]}\n"
        f"نسبت: {s['aspect']}\n\n"
        "همین تنظیمات را دکمهها تغییر میدهند، سپس «بساز» را بزن و فقط توصیفت را بنویس."
    )


def studio_keyboard(state: dict) -> InlineKeyboardMarkup:
    s = state["studio"]
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"ژانر: {GENRE_FA[s['genre']]}", callback_data="studio:genre")],
            [InlineKeyboardButton(f"نور: {LIGHT_FA[s['light']]}", callback_data="studio:light")],
            [InlineKeyboardButton(f"نسبت: {s['aspect']}", callback_data="studio:aspect")],
            [InlineKeyboardButton("🎬 بساز", callback_data="studio:generate")],
        ]
    )


async def on_studio(deps: Deps, user_id: int, chat_id: int, bot) -> None:
    state = _state(deps, user_id)
    await bot.send_message(chat_id, studio_text(state), reply_markup=studio_keyboard(state))


async def on_studio_set(deps: Deps, user_id: int, key: str, value: str | None, bot) -> None:
    state = _state(deps, user_id)
    studio = state["studio"]
    if key == "genre":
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
    return None


async def on_studio_generate(deps: Deps, user_id: int, bot) -> None:
    state = _state(deps, user_id)
    state["awaiting_image"] = True
    return None


def _enhance(prompt: str, genre: str, light: str) -> str:
    return f"{prompt.strip()} — {GENRE_FA[genre]}، {LIGHT_FA[light]}، جزئیات بالا، ترکیب حرفه ای"


async def on_pending_image(deps, user_id: int, bot) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_image"):
        return False
    prompt = state.pop("image_prompt", "")
    state.pop("awaiting_image", None)
    studio = state.get("studio", DEFAULT_STUDIO)
    await on_image(
        deps,
        user_id,
        user_id,
        prompt,
        bot,
        genre=studio["genre"],
        light=studio["light"],
        aspect=studio["aspect"],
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
) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(chat_id, "🎬 توصیف تصویر را بفرست تا بسازم.")
        return
    genre = genre if genre in GENRES else "cinematic"
    light = light if light in LIGHTS else "golden"
    aspect = aspect if aspect in ASPECTS else "1:1"
    await bot.send_chat_action(chat_id, "upload_photo")
    try:
        png = await ImageClient(deps.settings).generate(
            _enhance(prompt, genre, light),
            deps.settings.models.image_model,
            SIZES[aspect],
        )
    except ImageError as exc:
        await bot.send_message(chat_id, f"🎬 {exc}")
        return
    await bot.send_photo(
        chat_id,
        BytesIO(png),
        caption=f"🎬 {prompt[:150]}\n{GENRE_FA[genre]} · {LIGHT_FA[light]} · {aspect}",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🎛 استودیو", callback_data="studio:open")]]
        ),
    )
