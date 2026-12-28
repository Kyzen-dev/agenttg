"""Turn a weak user prompt into a compact image-generation brief with minimal token use."""
from __future__ import annotations

import logging
import re
from collections import OrderedDict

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
    "Rewrite the idea as one concise English image prompt (<=45 words): "
    "subject, composition, lighting, lens, palette, quality; keep the original subject; "
    "no unsafe content; output only the prompt."
)
PROMPT_MAX_CHARS = 360
PROMPT_MAX_TOKENS = 120
_CACHE_MAX = 128
_PROMPT_CACHE: OrderedDict[tuple, str] = OrderedDict()


def clear_prompt_cache() -> None:
    """Clear the in-memory enhancement cache (useful in tests or after config changes)."""
    _PROMPT_CACHE.clear()


def _fallback(raw: str, genre: str, light: str, aspect: str) -> str:
    return (
        f"{raw.strip()} — {GENRE_FA.get(genre, 'سینمایی')}، {LIGHT_FA.get(light, 'نور طلایی')}، "
        f"{aspect}، بدون متن یا واترمارک"
    )[:PROMPT_MAX_CHARS]


def _content_text(response) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, str):
                parts.append(block)
        content = "".join(parts)
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    return text.strip("`\"' ")


def _cache_key(
    text: str, genre: str, light: str, aspect: str, settings: Settings | None
) -> tuple:
    model = ""
    if settings is not None:
        models = getattr(settings, "models", None)
        model = str(getattr(models, "utility", "") or "")
    return (text, genre, light, aspect, model)


def _cache_get(key: tuple) -> str | None:
    value = _PROMPT_CACHE.get(key)
    if value is None:
        return None
    _PROMPT_CACHE.move_to_end(key)
    return value


def _cache_put(key: tuple, value: str) -> None:
    _PROMPT_CACHE[key] = value
    _PROMPT_CACHE.move_to_end(key)
    while len(_PROMPT_CACHE) > _CACHE_MAX:
        _PROMPT_CACHE.popitem(last=False)


def _with_token_cap(model):
    bind = getattr(model, "bind", None)
    if callable(bind):
        try:
            return bind(max_tokens=PROMPT_MAX_TOKENS)
        except Exception:
            return model
    return model


async def engineer_image_prompt(
    raw: str,
    *,
    genre: str = "cinematic",
    light: str = "golden",
    aspect: str = "1:1",
    settings: Settings | None = None,
    llm=None,
) -> str:
    text = re.sub(r"\s+", " ", (raw or "").strip())[:PROMPT_MAX_CHARS]
    if not text:
        return _fallback("subject", genre, light, aspect)
    cache_key = _cache_key(text, genre, light, aspect, settings) if llm is None else None
    if cache_key is not None:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
    try:
        model = llm or (build_utility_model(settings) if settings is not None else None)
        if model is None:
            return _fallback(text, genre, light, aspect)
        response = await _with_token_cap(model).ainvoke(
            [
                SystemMessage(SYSTEM),
                HumanMessage(f"{text}\nStyle: {genre}/{light}/{aspect}"),
            ]
        )
        brief = _content_text(response)
        if brief:
            brief = brief[:PROMPT_MAX_CHARS]
            if cache_key is not None:
                _cache_put(cache_key, brief)
            return brief
    except Exception as exc:
        logger.warning("prompt engineering failed, using fallback: %s", exc)
    return _fallback(text, genre, light, aspect)
