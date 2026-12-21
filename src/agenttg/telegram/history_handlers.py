"""Voice generation history from Cilla: /history and Mini App history page."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.telegram.keyboards import back_markup_for, back_row
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError


async def on_history(deps: Deps, chat_id: int, bot) -> None:
    try:
        rows = await CillaVoiceClient(deps.settings.voice.cilla_base_url).history(20)
    except VoiceUnavailableError:
        await bot.send_message(
            chat_id,
            "🎙 سرویس صوتی در دسترس نیست؛ تاریخچه قابل دریافت نیست.",
            reply_markup=back_markup_for(chat_id),
        )
        return
    if not rows:
        await bot.send_message(
            chat_id,
            "هنوز صدایی تولید نشده است. با /tts یک نمونه بساز.",
            reply_markup=back_markup_for(chat_id),
        )
        return
    base = deps.settings.voice.cilla_base_url.rstrip("/")
    lines = ["🕘 آخرین صداهای تولیدشده:\n"]
    buttons = []
    for row in rows:
        filename = row["filename"]
        lines.append(
            f"• {filename}\n  📅 {row.get('created', '—')} · ⏱ {row.get('duration', 0):.1f}s · 💾 {row.get('size_kb', 0):.0f}KB"
        )
        buttons.append([InlineKeyboardButton(f"▶️ {filename[:24]}", url=f"{base}/api/outputs/{filename}")])
    buttons.append(back_row())
    await bot.send_message(chat_id, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))
