"""Voice Studio: dedicated, professional voice workflows."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps

MODELS = ["mini", "lite"]
VOICES = ["parisa.wav", "voice1.wav", "voice2.wav"]
VOICE_FA = {"parisa.wav": "پریسا", "voice1.wav": "سارا", "voice2.wav": "امیر"}
DEFAULT = {"model": "mini", "voice": "parisa.wav", "last_text": ""}


def voice_studio_state(deps: Deps, user_id: int) -> dict:
    st = deps.user_state.setdefault(user_id, {})
    st.setdefault("voice_studio", dict(DEFAULT))
    return st["voice_studio"]


def _voice(s: dict) -> dict:
    return s["voice_studio"] if "voice_studio" in s else s


def voice_studio_text(state: dict) -> str:
    s = _voice(state)
    return (
        "🎙 استودیوی صدا\n\n"
        f"مدل سنتز: {s['model'].upper()}\n"
        f"گوینده: {VOICE_FA[s['voice']]}\n\n"
        "دو مسیر مستقل:\n"
        "• ویس → متن: رونویسی و نمایش متن پیامت\n"
        "• متن → صدا: بعد از کلیک، متن فارسی را بفرست\n\n"
        "تاریخچه، سه گزینه و دکمهٔ بازگشت هم در پایین است."
    )


def voice_studio_keyboard(state: dict) -> InlineKeyboardMarkup:
    state = {"voice_studio": _voice(state)}
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎙 ویس → متن", callback_data="vstudio:stt")],
            [InlineKeyboardButton("🗣 متن → صدا", callback_data="vstudio:tts")],
            [
                InlineKeyboardButton(f"مدل: {state['voice_studio']['model'].upper()}", callback_data="vstudio:model"),
                InlineKeyboardButton(f"صدا: {VOICE_FA[state['voice_studio']['voice']]}", callback_data="vstudio:voice"),
            ],
            [InlineKeyboardButton("🕘 تاریخچه", callback_data="vstudio:history")],
            [InlineKeyboardButton("◀ بازگشت", callback_data="nav:start")],
        ]
    )


async def on_voice_studio(deps: Deps, user_id: int, chat_id: int, bot) -> None:
    state = voice_studio_state(deps, user_id)
    await bot.send_message(chat_id, voice_studio_text(state), reply_markup=voice_studio_keyboard(state))


async def on_voice_studio_set(deps: Deps, user_id: int, key: str, bot) -> None:
    state = voice_studio_state(deps, user_id)
    if key == "model":
        state["model"] = MODELS[(MODELS.index(state["model"]) + 1) % len(MODELS)]
    elif key == "voice":
        state["voice"] = VOICES[(VOICES.index(state["voice"]) + 1) % len(VOICES)]


async def on_voice_studio_generate(deps: Deps, user_id: int, bot) -> None:
    studio = voice_studio_state(deps, user_id)
    state = deps.user_state.setdefault(user_id, {})
    state["awaiting_tts"] = True
    state.pop("awaiting_image", None)
    state["tts_model"] = studio["model"]
    state["tts_voice"] = studio["voice"]


async def on_voice_studio_stt(deps: Deps, user_id: int, bot) -> None:
    deps.user_state.setdefault(user_id, {})["awaiting_stt_text"] = True
