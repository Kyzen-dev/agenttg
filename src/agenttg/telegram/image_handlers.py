"""Telegram /image handler."""
from __future__ import annotations

from io import BytesIO

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError


async def on_image(deps: Deps, user_id: int, chat_id: int, prompt: str, bot) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(chat_id, "🎨 استفاده: /image موضوع تصویر را توصیف کن")
        return
    await bot.send_chat_action(chat_id, "upload_photo")
    try:
        png = await ImageClient(deps.settings).generate(prompt, deps.settings.models.image_model)
    except ImageError as exc:
        await bot.send_message(chat_id, f"🎨 {exc}")
        return
    await bot.send_photo(chat_id, BytesIO(png), caption=f"🎨 {prompt[:200]}")
