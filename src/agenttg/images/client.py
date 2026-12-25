"""Image generation/editing via 1xai OpenAI-compatible /images endpoints."""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re

import httpx

from agenttg.config import Settings

logger = logging.getLogger(__name__)

_QUALITIES = ("low", "medium", "high", "auto")
_GPT_IMAGE_SIZES = {"1024x1024", "1536x1024", "1024x1536"}
_SIZE_RE = re.compile(r"^(\d+)x(\d+)$")


class ImageError(Exception):
    """تولید تصویر ناموفق بود."""

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def detect_image_type(image: bytes) -> tuple[str, str]:
    """Return (filename, mime) from magic bytes so Telegram JPEG photos work with /images/edits."""
    data = image or b""
    if data.startswith(b"\xff\xd8\xff"):
        return "image.jpg", "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image.png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image.webp", "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image.gif", "image/gif"
    return "image.png", "image/png"


class ImageClient:
    def __init__(self, settings: Settings, client_factory=httpx.AsyncClient) -> None:
        self.settings = settings
        self.factory = client_factory

    def _base_url(self) -> str:
        base = self.settings.models.image_base_url or self.settings.models.onexai_base_url
        return base.rstrip("/")

    def _api_key(self) -> str:
        env_name = self.settings.models.image_api_key_env or "ONEXAI_API_KEY"
        api_key = os.environ.get(env_name) or ""
        if not api_key:
            raise ImageError(f"کلید تولید تصویر تنظیم نشده است (متغیر {env_name})")
        return api_key

    def _model(self, model: str | None) -> str:
        return model or self.settings.models.image_model

    @staticmethod
    def _normalize_size(size: str | None, model: str) -> str:
        """gpt-image models only accept the three standard OpenAI sizes."""
        raw = (size or "1024x1024").strip().lower()
        if raw in _GPT_IMAGE_SIZES:
            return raw
        if not (model or "").lower().startswith("gpt-image"):
            return raw
        match = _SIZE_RE.match(raw)
        if not match:
            return "1024x1024"
        width, height = int(match.group(1)), int(match.group(2))
        if height > width:
            return "1024x1536"
        if width > height:
            return "1536x1024"
        return "1024x1024"

    def _quality(self, quality: str | None) -> str:
        value = (quality or self.settings.models.image_quality or "low").strip().lower()
        return value if value in _QUALITIES else "low"

    @staticmethod
    def _quality_attempts(preferred: str) -> list[str]:
        if preferred == "low":
            return ["low"]
        return [preferred, "low"]

    @staticmethod
    def _provider_error(resp: httpx.Response) -> tuple[str, str]:
        payload = None
        try:
            payload = resp.json()
        except Exception:
            payload = None
        code = ""
        message = ""
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or err.get("type") or "").strip()
                msg = err.get("message") or err.get("detail")
                if msg:
                    message = str(msg).strip()
            elif isinstance(err, str) and err.strip():
                message = err.strip()
            if not message:
                for key in ("message", "detail"):
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        message = value.strip()
                        break
            if not code and isinstance(payload.get("code"), str):
                code = payload["code"].strip()
        if not message:
            text = (resp.text or "").strip()
            message = text[:200]
        return code, message[:300]

    def _provider_message(self, resp: httpx.Response) -> str:
        return self._provider_error(resp)[1]

    def _friendly_http_error(self, resp: httpx.Response) -> ImageError:
        status = resp.status_code
        code, detail = self._provider_error(resp)
        code_l = code.lower()
        show_detail = False
        if code_l == "insufficient_balance" or status == 402:
            code_l = "insufficient_balance"
            message = "اعتبار سرویس تصویر کافی نیست؛ لطفاً کمی بعد دوباره تلاش کن."
        elif code_l in {"key_capped", "workspace_limit", "plan_media_used", "feature_disabled"}:
            message = "سقف مصرف سرویس تصویر پر شده است؛ لطفاً بعداً دوباره تلاش کن."
        elif code_l in {"rate_limited", "rate_limit_exceeded", "too_many_calls"} or status == 429:
            code_l = code_l or "rate_limited"
            message = "سرویس تصویر شلوغ است؛ چند لحظه بعد دوباره تلاش کن."
        elif code_l in {"upstream_unavailable", "upstream_capacity"} or status >= 500:
            code_l = code_l or "upstream_unavailable"
            message = "سرویس تصویر موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن."
        elif code_l in {
            "authentication_error",
            "missing_api_key",
            "invalid_api_key",
            "account_disabled",
            "key_revoked",
            "key_ip_not_allowed",
            "key_scope_denied",
            "key_model_not_allowed",
        } or status in (401, 403):
            message = "دسترسی سرویس تصویر پذیرفته نشد؛ کلید یا تنظیمات سرویس را بررسی کن."
        elif code_l in {
            "model_not_offered",
            "model_retired",
            "model_not_priced",
            "not_found",
            "not_found_error",
            "path_not_found",
        } or status == 404:
            message = "مدل یا مسیر سرویس تصویر پیدا نشد."
        else:
            message = "درخواست تصویر پذیرفته نشد."
            show_detail = True
        if show_detail and detail:
            message = f"{message} ({detail})"
        return ImageError(message, code=code_l or None, status=status)

    async def _post(self, client: httpx.AsyncClient, url: str, attempts: int = 2, **kwargs) -> httpx.Response:
        """POST با یک تلاش مجدد کوتاه برای خطاهای گذرای 429/5xx."""
        last_resp: httpx.Response | None = None
        for attempt in range(attempts):
            resp = await client.post(url, **kwargs)
            if resp.status_code < 400:
                return resp
            error = self._friendly_http_error(resp)
            _, detail = self._provider_error(resp)
            logger.warning(
                "image provider error status=%s code=%s detail=%s",
                resp.status_code,
                error.code or "-",
                detail[:160],
            )
            if (
                resp.status_code in (429, 500, 502, 503, 504)
                and error.code != "key_capped"
                and attempt + 1 < attempts
            ):
                last_resp = resp
                await asyncio.sleep(1.5)
                continue
            raise error
        assert last_resp is not None
        raise self._friendly_http_error(last_resp)

    async def _parse_response(self, client: httpx.AsyncClient, resp: httpx.Response, error_text: str) -> list[bytes]:
        try:
            payload = resp.json()
        except Exception as exc:
            raise ImageError(error_text) from exc
        images = []
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        for item in entries:
            if not isinstance(item, dict):
                continue
            if "b64_json" in item:
                try:
                    images.append(base64.b64decode(item["b64_json"]))
                except Exception:
                    continue
            elif "url" in item:
                try:
                    image = await client.get(item["url"])
                except httpx.TimeoutException as exc:
                    raise ImageError("دریافت فایل تصویر طول کشید؛ دوباره تلاش کن.") from exc
                except httpx.HTTPError as exc:
                    raise ImageError("دریافت فایل تصویر از سرویس ممکن نشد.") from exc
                if image.status_code >= 400:
                    raise ImageError("دریافت فایل تصویر از سرویس ممکن نشد.")
                images.append(image.content)
        if not images:
            raise ImageError(error_text)
        return images

    @staticmethod
    def _wrap_transport_error(exc: Exception, action: str) -> ImageError:
        if isinstance(exc, httpx.TimeoutException):
            return ImageError("سرویس تصویر پاسخ نداد؛ چند لحظه بعد دوباره تلاش کن.")
        if isinstance(exc, httpx.HTTPError):
            return ImageError("ارتباط با سرویس تصویر برقرار نشد؛ اتصال را بررسی کن.")
        return ImageError(f"{action} ناموفق بود: {type(exc).__name__}")

    async def generate(
        self,
        prompt: str,
        model: str | None = None,
        size: str = "1024x1024",
        n: int = 1,
        quality: str | None = None,
    ) -> list[bytes]:
        api_key = self._api_key()
        url = f"{self._base_url()}/images/generations"
        chosen_model = self._model(model)
        normalized_size = self._normalize_size(size, chosen_model)
        preferred = self._quality(quality)
        try:
            async with self.factory(timeout=300) as client:
                last_error: ImageError | None = None
                for q in self._quality_attempts(preferred):
                    try:
                        resp = await self._post(
                            client,
                            url,
                            headers={"Authorization": f"Bearer {api_key}"},
                            json={
                                "model": chosen_model,
                                "prompt": prompt,
                                "n": max(1, min(n, 4)),
                                "size": normalized_size,
                                "quality": q,
                            },
                        )
                        return await self._parse_response(client, resp, "پاسخ تصویر نامعتبر است")
                    except ImageError as exc:
                        if exc.code == "insufficient_balance" and q != "low":
                            logger.warning("image quality %s hit insufficient balance; retrying with low", q)
                            last_error = exc
                            continue
                        raise
                assert last_error is not None
                raise last_error
        except ImageError:
            raise
        except Exception as exc:
            raise self._wrap_transport_error(exc, "تولید تصویر") from exc

    async def edit(
        self,
        image: bytes,
        prompt: str,
        model: str | None = None,
        size: str = "1024x1024",
        n: int = 1,
        quality: str | None = None,
    ) -> list[bytes]:
        """ویرایش عکس ارسال‌شدهٔ کاربر (پیش‌فرض: /images/edits استاندارد OpenAI روی 1xai)."""
        api_key = self._api_key()
        chosen_model = self._model(model)
        normalized_size = self._normalize_size(size, chosen_model)
        base = self._base_url()
        style = self.settings.models.image_edit_style
        preferred = self._quality(quality)
        try:
            async with self.factory(timeout=300) as client:
                last_error: ImageError | None = None
                for q in self._quality_attempts(preferred):
                    try:
                        if style == "references":
                            data_url = "data:image/png;base64," + base64.b64encode(image).decode()
                            resp = await self._post(
                                client,
                                f"{base}/images/generations",
                                headers={"Authorization": f"Bearer {api_key}"},
                                json={
                                    "model": chosen_model,
                                    "input_references": [data_url],
                                    "prompt": prompt,
                                    "n": max(1, min(n, 4)),
                                    "size": normalized_size,
                                    "quality": q,
                                },
                            )
                        else:
                            filename, content_type = detect_image_type(image)
                            resp = await self._post(
                                client,
                                f"{base}/images/edits",
                                headers={"Authorization": f"Bearer {api_key}"},
                                data={
                                    "model": chosen_model,
                                    "prompt": prompt,
                                    "n": str(max(1, min(n, 4))),
                                    "size": normalized_size,
                                    "quality": q,
                                },
                                files={"image": (filename, image, content_type)},
                            )
                        return await self._parse_response(client, resp, "پاسخ ویرایش تصویر نامعتبر است")
                    except ImageError as exc:
                        if exc.code == "insufficient_balance" and q != "low":
                            logger.warning("image edit quality %s hit insufficient balance; retrying with low", q)
                            last_error = exc
                            continue
                        raise
                assert last_error is not None
                raise last_error
        except ImageError:
            raise
        except Exception as exc:
            raise self._wrap_transport_error(exc, "ویرایش تصویر") from exc
