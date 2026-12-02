"""Telegram /image handler."""
from __future__ import annotations

from io import BytesIO

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError


async def on_pending_image(deps, user_id: int, bot) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_image"):
        return False
    prompt = state.pop("image_prompt", "")
    state.pop("awaiting_image", None)
    await on_image(deps, user_id, user_id, prompt, bot)
    return True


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
