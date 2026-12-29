"""Typed, single-file instance configuration (YAML + ${ENV_VAR} resolution)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_FULL_ENV_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
# این متغیرها اختیاری‌اند؛ نبودنشان خطا نیست (None می‌شوند)
OPTIONAL_ENV_VARS = {
    "TAVILY_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "YOUTUBE_PROXY_URL",
    "PAY_CARD_NUMBER",
    "PAY_CARD_HOLDER",
    "PAY_CARD_BANK",
    "PAY_CARD_WEBHOOK_SECRET",
    "PAY_IMAP_HOST",
    "PAY_IMAP_USER",
    "PAY_IMAP_PASSWORD",
    "PAY_IMAP_SENDER_FILTER",
    "PAY_ONLINE_PROVIDER",
    "PAY_ONLINE_MERCHANT_ID",
    "PAY_ONLINE_CALLBACK_URL",
    "PAY_TRON_ADDRESS",
    "PAY_TRON_API_KEY",
    "PAY_SUPPORT_USERNAME",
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
    support_ids: list[int] = Field(default_factory=list)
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
    rate_limit_per_minute: int = Field(default=30, ge=1, le=1000)
    enabled: bool = True


class WebappSettings(BaseModel):
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=8766, ge=1, le=65535)
    public_url: str = "http://127.0.0.1:8766"
    dev_tunnel: str | None = None


class PaymentsSettings(BaseModel):
    """پرداخت‌های جایگزین Stars: کارت‌به‌کارت خودکار، درگاه آنلاین و USDT-TRC20.

    هر روش فقط وقتی فعال می‌شود که فیلدهای لازمش پر شده باشند؛ نبودِ کلید/تنظیمات
    باعث خطای راه‌اندازی نمی‌شود و فقط همان روش در UI غیرفعال می‌ماند.
    """

    # کارت‌به‌کارت (تأیید خودکار با ایمیل پیامک‌های بانک یا وب‌هوک)
    card_number: str | None = None
    card_holder: str | None = None
    card_bank: str | None = None
    card_webhook_secret: str | None = None
    imap_host: str | None = None
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_ssl: bool = True
    imap_user: str | None = None
    imap_password: str | None = None
    imap_mailbox: str = "INBOX"
    imap_search: str = "UNSEEN"
    imap_sender_filter: str | None = None
    imap_poll_interval: int = Field(default=10, ge=3, le=300)
    card_order_ttl_minutes: int = Field(default=30, ge=1, le=1440)

    # درگاه آنلاین (زرین‌پال یا زیبال)
    online_provider: Literal["zarinpal", "zibal"] | None = None
    online_merchant_id: str | None = None
    online_callback_url: str | None = None
    online_sandbox: bool = False
    online_order_ttl_minutes: int = Field(default=30, ge=1, le=1440)

    # رمزارز USDT-TRC20 با پایش مستقیم تراکنش‌های آدرس
    crypto_trc20_address: str | None = None
    crypto_api_key: str | None = None
    crypto_poll_interval: int = Field(default=15, ge=5, le=300)
    crypto_order_ttl_minutes: int = Field(default=60, ge=1, le=1440)

    support_username: str | None = None

    @field_validator("online_provider", mode="before")
    @classmethod
    def _blank_provider_to_none(cls, value):
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text or text in ("none", "off", "disabled"):
            return None
        return text

    @field_validator(
        "card_number",
        "card_holder",
        "card_bank",
        "card_webhook_secret",
        "imap_host",
        "imap_user",
        "imap_password",
        "imap_sender_filter",
        "online_merchant_id",
        "online_callback_url",
        "crypto_trc20_address",
        "crypto_api_key",
        "support_username",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value):
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @property
    def card_ready(self) -> bool:
        number = re.sub(r"\D", "", self.card_number or "")
        return len(number) >= 16

    @property
    def card_imap_ready(self) -> bool:
        return bool(self.imap_host and self.imap_user and self.imap_password)

    @property
    def online_ready(self) -> bool:
        return bool(self.online_provider and self.online_merchant_id and self.online_callback_url)

    @property
    def crypto_ready(self) -> bool:
        address = (self.crypto_trc20_address or "").strip()
        return bool(re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", address))


class Settings(BaseModel):
    bot: BotSettings
    models: ModelsSettings
    persona: PersonaSettings = PersonaSettings()
    db: DbSettings = DbSettings()
    voice: VoiceSettings = VoiceSettings()
    tools: ToolSettings = ToolSettings()
    webapp: WebappSettings = WebappSettings()
    payments: PaymentsSettings = PaymentsSettings()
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
