"""Model factory: provider specs → chat models with fallback chains."""
from __future__ import annotations

import os

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from agenttg.config import ConfigError, Settings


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
            max_retries=2,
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


def build_main_model(settings: Settings) -> BaseChatModel:
    main = _build_one(settings.models.main, settings)
    fallbacks = [_build_one(f, settings) for f in settings.models.fallbacks]
    if fallbacks:
        return main.with_fallbacks(fallbacks, exceptions_to_handle=(Exception,))
    return main


def build_model_for_spec(settings: Settings, spec: str) -> BaseChatModel:
    return _build_one(spec, settings)


def build_utility_model(settings: Settings) -> BaseChatModel:
    utility = _build_one(settings.models.utility, settings)
    fallbacks = [
        _build_one(spec, settings)
        for spec in ("numes:deepseek/deepseek-v4.1-flash:free", "numes:moonshotai/kimi-k3.1-pro:free")
        if spec != settings.models.utility
    ]
    return utility.with_fallbacks(fallbacks, exceptions_to_handle=(Exception,)) if fallbacks else utility
