"""TTS from the bot: /tts <text> with model and voice callbacks."""
from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.voice.audio import wav_to_ogg
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text

logger = logging.getLogger(__name__)

VOICES = [("parisa.wav", "پریسا"), ("voice1.wav", "سارا"), ("voice2.wav", "امیر")]


def tts_model_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⚡ Mini", callback_data="tts:model:mini"), InlineKeyboardButton("💎 Lite", callback_data="tts:model:lite")],
            *[
                [InlineKeyboardButton(f"🎙 {label}", callback_data=f"tts:voice:{filename}")]
                for filename, label in VOICES
            ],
        ]
    )


async def on_pending_tts(deps, user_id: int, bot, chat_id: int | None = None) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_tts"):
        return False
    text = state.pop("tts_text", "")
    state.pop("awaiting_tts", None)
    await on_tts(deps, user_id, chat_id or user_id, text, state.get("tts_model", "mini"), state.get("tts_voice", deps.settings.voice.voice), bot)
    return True


async def on_tts(deps: Deps, user_id: int, chat_id: int, text: str, model: str, voice: str, bot) -> None:
    cilla = CillaVoiceClient(deps.settings.voice.cilla_base_url)
    try:
        spoken = prepare_spoken_text(text)
        if not spoken:
            await bot.send_message(chat_id, "فقط متن فارسی پشتیبانی می‌شود.")
            return
        await bot.send_chat_action(chat_id, "record_voice")
        async with deps.voice_lock:
            wav = await cilla.synthesize(spoken, model=model, voice=voice)
    except VoiceUnavailableError:
        await bot.send_message(chat_id, "🎙 سرویس صوتی در دسترس نیست. لطفاً چند لحظه بعد تلاش کنید.")
        return
    ogg = await wav_to_ogg(wav)
    if ogg is not None:
        await bot.send_voice(chat_id, ogg, caption=f"🎙 {model} · {voice}")
    else:
        await bot.send_audio(chat_id, wav, caption=f"🎙 {model} · {voice}")
