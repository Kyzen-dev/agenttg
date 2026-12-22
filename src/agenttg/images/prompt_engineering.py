"""Turn a weak user prompt into a professional image-generation brief."""
from __future__ import annotations

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from agenttg.config import Settings
from agenttg.models_registry import build_utility_model

logger = logging.getLogger(__name__)

GENRE_FA = {
    "cinematic": "سینمایی",
    "anime": "انیمه",
    "product": "محصول",
    "minimal": "مینیمال",
    "oil-painting": "نقاشی رنگ‌روغن",
    "watercolor": "آبرنگ",
    "3d-render": "رندر سه‌بعدی",
    "portrait-photo": "عکاسی پرتره",
    "fantasy": "فانتزی",
    "neon-punk": "نئون‌پانک",
    "pixel-art": "پیکسل‌آرت",
    "comic": "کمیک",
}
LIGHT_FA = {
    "golden": "نور طلایی",
    "neon": "نئون",
    "moody": "نور دراماتیک",
    "natural": "نور طبیعی",
    "studio": "نور استودیویی",
    "sunset": "غروب آفتاب",
    "night": "نور شبانه",
}
SYSTEM = (
    "You are a professional image prompt engineer. Rewrite the user's short idea into one compact "
    "English brief containing: subject, composition, lighting, lens, palette, quality constraints. "
    "Do not add unsafe content. Return only the brief, max 90 words. Keep the original subject."
)


def _fallback(raw: str, genre: str, light: str, aspect: str) -> str:
    return (
        f"{raw.strip()} — {GENRE_FA.get(genre, 'سینمایی')}، {LIGHT_FA.get(light, 'نور طلایی')}، "
        f"ترکیب حرفهای متقارن، لنز 50mm، رنگ هماهنگ، جزئیات بالا، نسبت {aspect}، بدون متن یا واترمارک"
    )[:600]


async def engineer_image_prompt(
    raw: str,
    *,
    genre: str = "cinematic",
    light: str = "golden",
    aspect: str = "1:1",
    settings: Settings | None = None,
    llm=None,
) -> str:
    text = (raw or "").strip()
    if not text:
        return _fallback("subject", genre, light, aspect)
    try:
        model = llm or (build_utility_model(settings) if settings is not None else None)
        if model is None:
            return _fallback(text, genre, light, aspect)
        response = await model.ainvoke(
            [
                SystemMessage(SYSTEM),
                HumanMessage(
                    f"Original idea: {text}\nStyle: {genre}, Light: {light}, Aspect: {aspect}. "
                    "Keep the original subject and produce a professional brief."
                ),
            ]
        )
        content = getattr(response, "content", "")
        if isinstance(content, list):
            content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
        brief = (content or "").strip()
        if brief:
            return f"{text}\n{brief}"[:600]
    except Exception as exc:
        logger.warning("prompt engineering failed, using fallback: %s", exc)
    return _fallback(text, genre, light, aspect)

