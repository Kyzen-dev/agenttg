"""Incoming voice message pipeline: STT → visible transcript → agent → optional TTS reply."""
from __future__ import annotations

import logging
from pathlib import Path

from agenttg.agent import Deps
from agenttg.telegram.handlers import on_text, voice_mode_of
from agenttg.voice.audio import wav_to_ogg
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text

logger = logging.getLogger(__name__)


async def on_voice(deps: Deps, chat_id: int, user_id: int, audio_path: Path | str, bot) -> None:
    charged = False
    if user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(chat_id, f"⏳ سهمیهٔ صوت فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.")
            return
        if deps.credits is not None:
            if not await deps.credits.spend(user_id, 1, "stt"):
                await bot.send_message(chat_id, "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.")
                return
            charged = True
    cilla = CillaVoiceClient(deps.settings.voice.cilla_base_url)
    try:
        async with deps.voice_lock:
            transcript = (await cilla.transcribe(Path(audio_path))).strip()
    except VoiceUnavailableError:
        if charged:
            await deps.credits.add(user_id, 1, "refund:stt")
        logger.warning("cilla transcribe unavailable")
        await bot.send_message(chat_id, "🎙 سرویس صوتی در دسترس نیست. لطفاً متن بنویسید یا کمی بعد تلاش کنید.")
        return
    if not transcript:
        if charged:
            await deps.credits.add(user_id, 1, "refund:stt")
        await bot.send_message(chat_id, "🎙 متن ویس قابل تشخیص نبود. لطفاً واضح‌تر و نزدیک‌تر به میکروفون بگویید.")
        return

    await bot.send_message(chat_id, f"🎙 متن پیام شما:\n{transcript}")
    final_text = await on_text(deps, chat_id, user_id, transcript, bot, stream_text=voice_mode_of(deps, user_id) != "on")
    if not final_text:
        return
    if voice_mode_of(deps, user_id) not in ("on", "auto"):
        return

    spoken = prepare_spoken_text(final_text)
    if not spoken:
        return
    try:
        await bot.send_chat_action(chat_id, "record_voice")
        async with deps.voice_lock:
            wav = await cilla.synthesize(
                spoken, model=deps.settings.voice.model, voice=deps.settings.voice.voice
            )
    except VoiceUnavailableError:
        await bot.send_message(chat_id, "🎙 سرویس صوتی در دسترس نیست؛ پاسخ متنی بالا کافی است.")
        return
    ogg = await wav_to_ogg(wav)
    if ogg is not None:
        await bot.send_voice(chat_id, ogg, caption=final_text[:200])
    else:
        await bot.send_audio(chat_id, wav, caption=final_text[:200])
