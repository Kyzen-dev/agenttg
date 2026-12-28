"""generate_image agent tool: generate an image and send it in the current chat."""
from __future__ import annotations

from io import BytesIO

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool

from agenttg.config import Settings
from agenttg.images.client import ImageClient, ImageError

_SIZES = {"1:1": "1024x1024", "9:16": "1024x1536", "16:9": "1536x1024"}
_AGENT_PROMPT_MAX_CHARS = 600


def image_tools(settings: Settings, *, client_factory=ImageClient) -> list[BaseTool]:
    @tool
    async def generate_image(prompt: str, aspect: str = "1:1", *, runtime: ToolRuntime) -> str:
        """تولید تصویر از توصیف متنی و ارسال آن در همین چت. aspect یکی از 1:1، 9:16، 16:9 است."""
        text = (prompt or "").strip()[:_AGENT_PROMPT_MAX_CHARS]
        if not text:
            return "⚠️ توصیف تصویر خالی است."
        if not settings.tools.image_enabled:
            return "⚠️ تولید تصویر در این نصب غیرفعال است."
        context = getattr(runtime, "context", None) or {}
        bot = context.get("bot")
        chat_id = context.get("chat_id") or 0
        user_id = int(context.get("user_id") or 0)
        if bot is None or not chat_id:
            return "⚠️ ارسال تصویر در این جلسه ممکن نیست."
        credits = context.get("credits")
        charged = False
        if (
            not settings.bot.unlimited
            and user_id not in settings.bot.admin_ids
            and credits is not None
        ):
            if not await credits.spend(user_id, 1, "agent_image"):
                return "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین."
            charged = True
        size = _SIZES.get(aspect, _SIZES["1:1"])
        try:
            images = await client_factory(settings).generate(text, settings.models.image_model, size, n=1)
        except Exception as exc:
            if charged:
                await credits.add(user_id, 1, "refund:agent_image")
            reason = str(exc) if isinstance(exc, ImageError) else type(exc).__name__
            return f"⚠️ تولید تصویر ناموفق بود: {reason}"
        image = images[0] if images else b""
        if not image:
            if charged:
                await credits.add(user_id, 1, "refund:agent_image")
            return "⚠️ تصویری تولید نشد."
        try:
            await bot.send_photo(chat_id, BytesIO(image), caption=f"🖼 {text[:120]}")
        except Exception:
            if charged:
                await credits.add(user_id, 1, "refund:agent_image")
            return "⚠️ ارسال تصویر به چت ممکن نشد."
        return "🖼 تصویر ساخته و ارسال شد."

    return [generate_image]
