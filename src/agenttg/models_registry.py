"""Model factory: provider specs → chat models with fallback chains."""
from __future__ import annotations

import logging
import os

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from agenttg.config import ConfigError, Settings

logger = logging.getLogger(__name__)


def _build_one(spec: str, settings: Settings) -> BaseChatModel:
    if ":" not in spec:
        raise ConfigError(f"فرمت مدل نامعتبر است (provider:model لازم است): {spec}")
    if spec.startswith("numes:"):
        api_key = os.environ.get("NUMES_API_KEY")
        return ChatOpenAI(
            model=spec.split(":", 1)[1],
            base_url=settings.models.numes_base_url,
            api_key=api_key or "local-no-key",
            max_retries=2,
            use_responses_api=False,
        )
    if spec.startswith("1xai:"):
        env_name = settings.models.api_key_env_map.get("1xai") or "ONEXAI_API_KEY"
        api_key = os.environ.get(env_name)
        if not api_key:
            raise ConfigError(f"کلید 1xai تنظیم نشده است (متغیر {env_name})")
        return ChatOpenAI(
            model=spec.split(":", 1)[1],
            base_url=settings.models.onexai_base_url,
            api_key=api_key,
            # خطای گذرا (429/5xx) باید فوراً به مدل جایگزین برود؛ retry داخلی
            # OpenAI با هدر Retry-After می‌تواند ده‌ها ثانیه کاربر را منتظر بگذارد.
            max_retries=0,
            use_responses_api=False,
        )
    if spec.startswith("openai-compatible:"):
        if not settings.models.base_url:
            raise ConfigError("برای openai-compatible مقدار models.base_url لازم است")
        env_name = settings.models.api_key_env_map.get("openai-compatible")
        api_key = os.environ.get(env_name) if env_name else None
        return ChatOpenAI(
            model=spec.split(":", 1)[1],
            base_url=settings.models.base_url,
            api_key=api_key or "local-no-key",  # سرورهای لوکال بدون کلید
            max_retries=2,
            use_responses_api=False,  # Hyper/OpenAI-compatible streaming با chat/completions پایدارتر است
        )
    try:
        return init_chat_model(spec, max_retries=2)
    except Exception as exc:
        raise ConfigError(f"مدل ناشناخته یا نامعتبر: {spec} ({exc})") from exc


def _safe_build(spec: str, settings: Settings) -> BaseChatModel | None:
    try:
        return _build_one(spec, settings)
    except Exception as exc:
        logger.warning("fallback model %s could not be built: %s", spec, exc)
        return None


def _with_fallbacks(
    primary_spec: str,
    primary: BaseChatModel,
    fallback_specs: list[str],
    settings: Settings,
) -> BaseChatModel:
    fallbacks: list[BaseChatModel] = []
    seen = {primary_spec}
    for spec in fallback_specs:
        if not spec or spec in seen:
            continue
        seen.add(spec)
        model = _safe_build(spec, settings)
        if model is not None:
            fallbacks.append(model)
    if fallbacks:
        return primary.with_fallbacks(fallbacks, exceptions_to_handle=(Exception,))
    return primary


def build_main_model(settings: Settings) -> BaseChatModel:
    main_spec = settings.models.main
    main = _build_one(main_spec, settings)
    return _with_fallbacks(main_spec, main, list(settings.models.fallbacks), settings)


def build_model_for_spec(settings: Settings, spec: str) -> BaseChatModel:
    """ساخت مدل برای یک spec مشخص با زنجیرهٔ fallback به مدل اصلی و fallbackهای سرور."""
    primary = _build_one(spec, settings)
    fallback_specs = [settings.models.main, *settings.models.fallbacks]
    return _with_fallbacks(spec, primary, fallback_specs, settings)


def build_utility_model(settings: Settings) -> BaseChatModel:
    utility_spec = settings.models.utility
    utility = _build_one(utility_spec, settings)
    fallback_specs = [settings.models.main, *settings.models.fallbacks]
    return _with_fallbacks(utility_spec, utility, fallback_specs, settings)
