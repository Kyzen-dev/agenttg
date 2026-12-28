"""Typed, single-file instance configuration (YAML + ${ENV_VAR} resolution)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_FULL_ENV_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
# این متغیرها اختیاری‌اند؛ نبودنشان خطا نیست (None می‌شوند)
OPTIONAL_ENV_VARS = {
    "TAVILY_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "YOUTUBE_PROXY_URL",
}


class ConfigError(Exception):
    """خطای پیکربندی با پیام فارسی."""


def _resolve(value: Any) -> Any:
    if isinstance(value, str):
        full = _FULL_ENV_RE.match(value)
        if full and full.group(1) not in os.environ and full.group(1) in OPTIONAL_ENV_VARS:
            return None

        def repl(m: re.Match) -> str:
            name = m.group(1)
            if name not in os.environ:
                if name in OPTIONAL_ENV_VARS:
                    return ""
                raise ConfigError(f"متغیر محیطی {name} تنظیم نشده است")
            return os.environ[name]

        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _resolve(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v) for v in value]
    return value


class BotSettings(BaseModel):
    token: str
    admin_ids: list[int] = Field(default_factory=list)
    allowed_user_ids: list[int] = Field(default_factory=list)
    public: bool = False
    polling: bool = True
    stream_draft: bool = False
    # فاز تست تیم فنی: وقتی true است هیچ سقف نرخی/سهمیه‌ای/اعتباری اعمال نمی‌شود (مرزهای امنیتی سر جایشان‌اند)
    unlimited: bool = False


class ModelsSettings(BaseModel):
    main: str
    utility: str
    fallbacks: list[str] = Field(default_factory=list)
    base_url: str | None = None
    numes_base_url: str = "https://api.numes.ai/api/v1"
    onexai_base_url: str = "https://1xai.ir/v1"
    inline_model: str = "deepseek/deepseek-v4.1-flash:free"
    image_model: str = "gpt-image-2.6-flare"
    image_quality: Literal["low", "medium", "high", "auto"] = "low"
    image_base_url: str | None = None
    image_api_key_env: str = "ONEXAI_API_KEY"
    image_edit_style: Literal["edits", "references"] = "edits"
    api_key_env_map: dict[str, str] = Field(default_factory=dict)
    pricing: dict[str, list[float]] = Field(default_factory=dict)
    pricing_currency: str = "USD"
    vision_model: str | None = None


class PersonaSettings(BaseModel):
    name: str = "دستیار"
    tone: str = "صمیمی و دقیق"


class DbSettings(BaseModel):
    sqlite_path: Path = Path("data/agenttg.db")
    postgres_dsn: str | None = None


class VoiceSettings(BaseModel):
    cilla_base_url: str = "http://127.0.0.1:8000"
    mode: Literal["off", "on", "auto"] = "off"
    model: Literal["lite", "mini"] = "lite"
    voice: str = "parisa.wav"


class ToolSettings(BaseModel):
    tavily_api_key: str | None = None
    image_enabled: bool = False
    youtube_proxy_url: str | None = None
    youtube_invidious_instances: list[str] = Field(default_factory=list)
    youtube_third_party_fallback: bool = True


class TelegramActionsSettings(BaseModel):
    rate_limit_per_minute: int = 30
    enabled: bool = True


class WebappSettings(BaseModel):
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8766
    public_url: str = "http://127.0.0.1:8766"
    dev_tunnel: str | None = None


class Settings(BaseModel):
    bot: BotSettings
    models: ModelsSettings
    persona: PersonaSettings = PersonaSettings()
    db: DbSettings = DbSettings()
    voice: VoiceSettings = VoiceSettings()
    tools: ToolSettings = ToolSettings()
    webapp: WebappSettings = WebappSettings()
    telegram_actions: TelegramActionsSettings = TelegramActionsSettings()
    mcp_servers: dict[str, Any] = Field(default_factory=dict)


def load_env_file(path: Path = Path(".env")) -> None:
    """بارگذاری سادهٔ .env (بدون بازنویسی متغیرهای موجود؛ مقاوم به BOM)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_settings(config_path: Path) -> Settings:
    raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError("فایل پیکربندی معتبر نیست (باید mapping باشد)")
    try:
        resolved = _resolve(raw)
        return Settings.model_validate(resolved)
    except ConfigError:
        raise
    except Exception as exc:  # pydantic ValidationError → پیام فارسی
        raise ConfigError(f"پیکربندی نامعتبر است: {exc}") from exc
