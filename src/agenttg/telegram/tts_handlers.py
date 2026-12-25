"""TTS from the bot: /tts <text> with model and voice callbacks."""
from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.keyboards import back_markup_for, back_row
from agenttg.telegram.progress import ProgressCard
from agenttg.voice.audio import wav_to_ogg
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text

logger = logging.getLogger(__name__)

VOICES = [("parisa.wav", "پریسا"), ("voice1.wav", "سارا"), ("voice2.wav", "امیر")]


def tts_model_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⚡ Mini (سریع)", callback_data="tts:model:mini"), InlineKeyboardButton("💎 Lite (باکیفیت)", callback_data="tts:model:lite")],
            *[[InlineKeyboardButton(f"🎙 {label}", callback_data=f"tts:voice:{filename}")] for filename, label in VOICES],
            [InlineKeyboardButton("❌ انصراف", callback_data="nav:start")],
        ]
    )


def tts_result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔁 بازتولید", callback_data="vstudio:regen"),
                InlineKeyboardButton("🗣 متن جدید", callback_data="vstudio:tts"),
            ],
            [
                InlineKeyboardButton("🎛 استودیو صدا", callback_data="vstudio:open"),
                InlineKeyboardButton("🏠 خانه", callback_data="nav:start"),
            ],
        ]
    )


async def on_pending_tts(deps, user_id: int, bot, chat_id: int | None = None) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_tts"):
        return False
    text = state.pop("tts_text", "")
    state.pop("awaiting_tts", None)
    await on_tts(
        deps,
        user_id,
        chat_id or user_id,
        text,
        state.get("tts_model", "mini"),
        state.get("tts_voice", deps.settings.voice.voice),
        bot,
    )
    return True


async def on_tts(deps: Deps, user_id: int, chat_id: int, text: str, model: str, voice: str, bot) -> None:
    stored = {}
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(user_id)
    if model == deps.settings.voice.model and stored.get("tts_model"):
        model = stored["tts_model"]
    if voice == deps.settings.voice.voice and stored.get("tts_voice"):
        voice = stored["tts_voice"]
    spoken = prepare_spoken_text(text)
    if not spoken:
        await bot.send_message(
            chat_id,
            "⚠️ فقط متن فارسی پشتیبانی می‌شود (متن ارسالی پس از پاک‌سازی خالی بود).",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🗣 تلاش با متن دیگر", callback_data="vstudio:tts")],
                    [InlineKeyboardButton("◀ استودیو صدا", callback_data="vstudio:open")],
                ]
            ),
        )
        return
    charged = False
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
            chat_id,
            f"⏳ سهمیهٔ صدا فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
            reply_markup=back_markup_for(chat_id),
        )
            return
        if deps.credits is not None:
            if not await deps.credits.spend(user_id, 1, "tts"):
                await bot.send_message(
                    chat_id,
                    "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [InlineKeyboardButton("⭐ خرید اعتبار", callback_data="nav:economy")],
                            back_row(),
                        ]
                    ),
                )
                return
            charged = True
    studio_state = deps.user_state.setdefault(user_id, {}).setdefault(
        "voice_studio", {"model": model, "voice": voice, "last_text": ""}
    )
    studio_state["last_text"] = text
    card = await ProgressCard.start(deps, user_id, chat_id, bot, "🎙 ساخت صدای فارسی", "record_voice")
    cilla = CillaVoiceClient(deps.settings.voice.cilla_base_url)
    sent_audio = False
    try:
        await card.stage("آماده‌سازی متن", 1)
        if deps.voice_lock.locked():
            await card.stage("در صف سرویس صوتی", 2)
        async with deps.voice_lock:
            await card.stage("سنتز صدا", 3)
            wav = await cilla.synthesize(spoken, model=model, voice=voice)
        if deps.voice_assets is not None:
            try:
                await deps.voice_assets.add(user_id, wav, text, model, voice)
            except Exception as exc:
                logger.warning("voice asset save failed: %s", exc)
        if card.cancelled():
            if charged:
                await deps.credits.add(user_id, 1, "refund:tts_cancelled")
            await card.failed("تولید توسط کاربر لغو شد")
            return
        await card.stage("تبدیل به OGG", 4)
        ogg = await wav_to_ogg(wav)
        if card.cancelled():
            if charged:
                await deps.credits.add(user_id, 1, "refund:tts_cancelled")
            await card.failed("تولید توسط کاربر لغو شد")
            return
        keyboard = tts_result_keyboard()
        voice_label = dict(VOICES).get(voice, voice)
        caption = f"🎙 {model.upper()} · {voice_label}"
        if ogg is not None:
            await bot.send_voice(chat_id, ogg, caption=caption, reply_markup=keyboard)
        else:
            await bot.send_audio(chat_id, wav, caption=caption, reply_markup=keyboard)
        sent_audio = True
        await card.done("🎙 صدا آماده شد")
    except VoiceUnavailableError:
        if charged:
            await deps.credits.add(user_id, 1, "refund:tts")
        await card.failed("سرویس صوتی در دسترس نیست. چند لحظه بعد دوباره امتحان کنید.")
    except Exception:
        if charged and not sent_audio:
            await deps.credits.add(user_id, 1, "refund:tts_error")
        logger.exception("tts generation failed unexpectedly")
        await card.failed("ساخت صدا با خطای غیرمنتظره متوقف شد؛ اگر اعتباری کم شده بود برگشت داده شد.")
    finally:
        if not card.closed:
            await card.failed("ساخت صدا با خطای غیرمنتظره متوقف شد.")
