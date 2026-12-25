"""Incoming voice message pipeline: STT → visible transcript → agent → optional TTS reply."""
from __future__ import annotations

import logging
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.handlers import on_text, voice_mode_of
from agenttg.telegram.keyboards import back_markup_for, chat_nav_keyboard
from agenttg.voice.audio import wav_to_ogg
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text

logger = logging.getLogger(__name__)


async def _user_tts_prefs(deps: Deps, user_id: int) -> tuple[str, str]:
    stored = {}
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(user_id)
    state = deps.user_state.get(user_id, {})
    studio = state.get("voice_studio", {})
    model = (
        state.get("tts_model")
        or stored.get("tts_model")
        or studio.get("model")
        or deps.settings.voice.model
    )
    voice = (
        state.get("tts_voice")
        or stored.get("tts_voice")
        or studio.get("voice")
        or deps.settings.voice.voice
    )
    return model, voice


async def send_voice_reply(deps: Deps, chat_id: int, user_id: int, final_text: str, bot) -> bool:
    """تبدیل پاسخ متنی به پیام صوتی فارسی با تنظیمات هر کاربر."""
    spoken = prepare_spoken_text(final_text)
    if not spoken:
        return False
    model, voice = await _user_tts_prefs(deps, user_id)
    cilla = CillaVoiceClient(deps.settings.voice.cilla_base_url)
    try:
        try:
            await bot.send_chat_action(chat_id, "record_voice")
        except Exception:
            pass
        async with deps.voice_lock:
            wav = await cilla.synthesize(spoken, model=model, voice=voice)
    except Exception as exc:
        if not isinstance(exc, VoiceUnavailableError):
            logger.warning("voice reply failed unexpectedly: %s", exc)
        await bot.send_message(chat_id, "🎙 سرویس صوتی در دسترس نیست؛ پاسخ متنی بالا کافی است.")
        return False
    if deps.voice_assets is not None:
        try:
            await deps.voice_assets.add(user_id, wav, final_text[:600], model, voice)
        except Exception as exc:
            logger.debug("voice reply archive skipped: %s", exc)
    ogg = await wav_to_ogg(wav)
    nav_markup = chat_nav_keyboard() if chat_id > 0 else None
    if ogg is not None:
        await bot.send_voice(chat_id, ogg, caption=final_text[:200], reply_markup=nav_markup)
    else:
        await bot.send_audio(chat_id, wav, caption=final_text[:200], reply_markup=nav_markup)
    return True


async def maybe_reply_voice_for_text(deps: Deps, chat_id: int, user_id: int, final_text: str | None, bot) -> bool:
    """وقتی حالت voice_mode روی 'on' است، برای پیام متنی هم پاسخ صوتی می‌فرستد."""
    if not final_text:
        return False
    if voice_mode_of(deps, user_id) != "on":
        return False
    return await send_voice_reply(deps, chat_id, user_id, final_text, bot)


def stt_result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("💬 ارسال به گفتگو", callback_data="vstudio:send_stt")],
            [
                InlineKeyboardButton("🎙 ویس دیگر", callback_data="vstudio:stt"),
                InlineKeyboardButton("🎛 استودیو صدا", callback_data="vstudio:open"),
            ],
            [InlineKeyboardButton("🏠 خانه", callback_data="nav:start")],
        ]
    )


async def on_voice(deps: Deps, chat_id: int, user_id: int, audio_path: Path | str, bot) -> None:
    charged = False
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
            chat_id,
            f"⏳ سهمیهٔ صوت فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
            reply_markup=back_markup_for(chat_id),
        )
            return
        if deps.credits is not None:
            if not await deps.credits.spend(user_id, 1, "stt"):
                await bot.send_message(
                    chat_id,
                    "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("⭐ خرید اعتبار", callback_data="nav:economy")]]
                    ),
                )
                return
            charged = True
    cilla = CillaVoiceClient(deps.settings.voice.cilla_base_url)
    try:
        async with deps.voice_lock:
            transcript = (await cilla.transcribe(Path(audio_path))).strip()
    except Exception as exc:
        if charged:
            await deps.credits.add(user_id, 1, "refund:stt")
        if isinstance(exc, VoiceUnavailableError):
            logger.warning("cilla transcribe unavailable")
        else:
            logger.warning("cilla transcribe failed unexpectedly: %s", exc)
        await bot.send_message(
            chat_id,
            "🎙 سرویس صوتی در دسترس نیست. لطفاً متن بنویسید یا کمی بعد تلاش کنید.",
            reply_markup=back_markup_for(chat_id),
        )
        return
    if not transcript:
        if charged:
            await deps.credits.add(user_id, 1, "refund:stt")
        await bot.send_message(
            chat_id,
            "🎙 متن ویس قابل تشخیص نبود. لطفاً واضح‌تر و نزدیک‌تر به میکروفون بگویید.",
            reply_markup=back_markup_for(chat_id),
        )
        return

    state = deps.user_state.setdefault(user_id, {})
    if state.pop("awaiting_stt_text", None):
        state["last_stt_text"] = transcript
        await bot.send_message(
            chat_id,
            f"🎙 متن رونویسی‌شده:\n\n{transcript}",
            reply_markup=stt_result_keyboard(),
        )
        return

    await bot.send_message(chat_id, f"🎙 متن پیام شما:\n{transcript}")
    mode = voice_mode_of(deps, user_id)
    final_text = await on_text(deps, chat_id, user_id, transcript, bot, stream_text=mode != "on")
    if not final_text:
        return
    if mode not in ("on", "auto"):
        return

    await send_voice_reply(deps, chat_id, user_id, final_text, bot)
