"""Voice Studio: dedicated, professional voice workflows."""
from __future__ import annotations

from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.voice.audio import wav_to_ogg

MODELS = ["mini", "lite"]
VOICES = ["parisa.wav", "voice1.wav", "voice2.wav"]
VOICE_FA = {"parisa.wav": "پریسا", "voice1.wav": "سارا", "voice2.wav": "امیر"}
DEFAULT = {"model": "mini", "voice": "parisa.wav", "last_text": ""}


def voice_studio_state(deps: Deps, user_id: int) -> dict:
    st = deps.user_state.setdefault(user_id, {})
    studio = st.setdefault("voice_studio", dict(DEFAULT))
    if st.get("tts_model") in MODELS and "model" not in studio:
        studio["model"] = st["tts_model"]
    if st.get("tts_voice") in VOICES and "voice" not in studio:
        studio["voice"] = st["tts_voice"]
    return studio


def _voice(s: dict) -> dict:
    return {**DEFAULT, **(s["voice_studio"] if "voice_studio" in s else s)}


def voice_studio_text(state: dict) -> str:
    s = _voice(state)
    last_hint = f"\nآخرین متن: «{s['last_text'][:45]}»" if s.get("last_text") else ""
    return (
        "🎙 استودیوی صدا · خانه › صدا\n\n"
        f"⚡ مدل سنتز: {s['model'].upper()}\n"
        f"🗣 گوینده: {VOICE_FA.get(s['voice'], s['voice'])}{last_hint}\n\n"
        "• ویس → متن: رونویسی دقیق ویس فارسی (با دکمهٔ ارسال به گفتگو)\n"
        "• متن → صدا: تبدیل متن فارسی به پیام صوتی با گویندهٔ انتخابی"
    )


def voice_studio_keyboard(state: dict) -> InlineKeyboardMarkup:
    s = _voice(state)
    rows = [
        [
            InlineKeyboardButton("🎙 ویس → متن", callback_data="vstudio:stt"),
            InlineKeyboardButton("🗣 متن → صدا", callback_data="vstudio:tts"),
        ],
        [
            InlineKeyboardButton(f"⚡ مدل: {s['model'].upper()}", callback_data="vstudio:model"),
            InlineKeyboardButton(f"🎙 صدا: {VOICE_FA.get(s['voice'], s['voice'])}", callback_data="vstudio:voice"),
        ],
    ]
    if s.get("last_text"):
        rows.append([InlineKeyboardButton("🔁 بازتولید آخرین متن", callback_data="vstudio:regen")])
    rows.append([InlineKeyboardButton("🕘 تاریخچهٔ صداهای من", callback_data="vstudio:history")])
    rows.append([InlineKeyboardButton("🏠 بازگشت به خانه", callback_data="nav:start")])
    return InlineKeyboardMarkup(rows)


async def on_voice_studio(deps: Deps, user_id: int, chat_id: int, bot) -> None:
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(user_id)
        studio = voice_studio_state(deps, user_id)
        if stored.get("tts_model") in MODELS:
            studio["model"] = stored["tts_model"]
        if stored.get("tts_voice") in VOICES:
            studio["voice"] = stored["tts_voice"]
    state = voice_studio_state(deps, user_id)
    await bot.send_message(chat_id, voice_studio_text(state), reply_markup=voice_studio_keyboard(state))


async def on_voice_studio_set(deps: Deps, user_id: int, key: str, bot) -> None:
    state = voice_studio_state(deps, user_id)
    user_root = deps.user_state.setdefault(user_id, {})
    if key == "model":
        state["model"] = MODELS[(MODELS.index(state["model"]) + 1) % len(MODELS)]
        user_root["tts_model"] = state["model"]
        if deps.settings_store is not None:
            await deps.settings_store.set(user_id, tts_model=state["model"])
    elif key == "voice":
        state["voice"] = VOICES[(VOICES.index(state["voice"]) + 1) % len(VOICES)]
        user_root["tts_voice"] = state["voice"]
        if deps.settings_store is not None:
            await deps.settings_store.set(user_id, tts_voice=state["voice"])


async def on_voice_studio_generate(deps: Deps, user_id: int, bot) -> None:
    studio = voice_studio_state(deps, user_id)
    state = deps.user_state.setdefault(user_id, {})
    state["awaiting_tts"] = True
    state.pop("awaiting_image", None)
    state.pop("awaiting_stt_text", None)
    state["tts_model"] = studio["model"]
    state["tts_voice"] = studio["voice"]


async def on_voice_studio_stt(deps: Deps, user_id: int, bot) -> None:
    state = deps.user_state.setdefault(user_id, {})
    state["awaiting_stt_text"] = True
    state.pop("awaiting_tts", None)


async def voice_assets_view(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    """نمایش آرشیو صوتی اختصاصی هر کاربر با دکمهٔ پخش و حذف."""
    rows = await deps.voice_assets.list(user_id, limit=8) if deps.voice_assets is not None else []
    if not rows:
        return (
            "🕘 تاریخچهٔ صداهای من · خانه › صدا › تاریخچه\n\n"
            "هنوز صدایی تولید نکرده‌ای. از دکمهٔ «🗣 متن → صدا» اولین نمونه را بساز.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🗣 متن → صدا", callback_data="vstudio:tts")],
                    [
                        InlineKeyboardButton("◀ استودیو صدا", callback_data="vstudio:open"),
                        InlineKeyboardButton("🏠 خانه", callback_data="nav:start"),
                    ],
                ]
            ),
        )
    lines = ["🕘 تاریخچهٔ صداهای من · خانه › صدا › تاریخچه\n"]
    buttons = []
    for idx, row in enumerate(rows, 1):
        voice_label = VOICE_FA.get(row["voice"], row["voice"])
        snippet = (row["text"] or "").strip().replace("\n", " ")[:36]
        lines.append(f"{idx}. «{snippet}» · {row['model'].upper()} ({voice_label}) · {row['duration']:.1f}s")
        aid = row["id"]
        buttons.append(
            [
                InlineKeyboardButton(f"▶️ پخش #{idx}", callback_data=f"vasset:play:{aid}"),
                InlineKeyboardButton("🗑", callback_data=f"vasset:del:{aid}"),
            ]
        )
    buttons.append(
        [
            InlineKeyboardButton("◀ استودیو صدا", callback_data="vstudio:open"),
            InlineKeyboardButton("🏠 خانه", callback_data="nav:start"),
        ]
    )
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def send_voice_asset(deps: Deps, user_id: int, chat_id: int, asset_id: str, bot) -> bool:
    if deps.voice_assets is None:
        return False
    asset = await deps.voice_assets.get(user_id, asset_id)
    if asset is None or not Path(asset["path"]).exists():
        return False
    wav = Path(asset["path"]).read_bytes()
    ogg = await wav_to_ogg(wav)
    voice_label = VOICE_FA.get(asset["voice"], asset["voice"])
    caption = f"🎙 {asset['model'].upper()} · {voice_label}\n{(asset['text'] or '')[:160]}"
    if ogg is not None:
        await bot.send_voice(chat_id, ogg, caption=caption)
    else:
        await bot.send_audio(chat_id, wav, caption=caption)
    return True
