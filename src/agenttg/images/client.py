"""Image generation/editing via 1xai OpenAI-compatible /images endpoints."""
from __future__ import annotations

import asyncio
import base64
import os

import httpx

from agenttg.config import Settings


class ImageError(Exception):
    """تولید تصویر ناموفق بود."""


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
    def _provider_message(resp: httpx.Response) -> str:
        try:
            payload = resp.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("detail")
                if msg:
                    return str(msg).strip()[:300]
            elif isinstance(err, str) and err.strip():
                return err.strip()[:300]
            for key in ("message", "detail"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()[:300]
        text = (resp.text or "").strip()
        return text[:200] if text else ""

    def _friendly_http_error(self, resp: httpx.Response) -> str:
        status = resp.status_code
        detail = self._provider_message(resp)
        if status in (401, 403):
            base = "کلید یا دسترسی سرویس تصویر پذیرفته نشد."
        elif status == 429:
            base = "سرویس تصویر شلوغ است؛ چند لحظه بعد دوباره تلاش کن."
        elif status == 404:
            base = "مدل یا مسیر سرویس تصویر پیدا نشد."
        elif status >= 500:
            base = "سرویس تصویر موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن."
        else:
            base = "درخواست تصویر پذیرفته نشد."
        if detail:
            return f"{base} ({detail})"
        return base

    async def _post(self, client: httpx.AsyncClient, url: str, attempts: int = 2, **kwargs) -> httpx.Response:
        """POST با یک تلاش مجدد کوتاه برای خطاهای گذرای 429/5xx."""
        last_resp: httpx.Response | None = None
        for attempt in range(attempts):
            resp = await client.post(url, **kwargs)
            if resp.status_code < 400:
                return resp
            if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                last_resp = resp
                await asyncio.sleep(1.5)
                continue
            raise ImageError(self._friendly_http_error(resp))
        assert last_resp is not None
        raise ImageError(self._friendly_http_error(last_resp))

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
    ) -> list[bytes]:
        api_key = self._api_key()
        url = f"{self._base_url()}/images/generations"
        try:
            async with self.factory(timeout=300) as client:
                resp = await self._post(
                    client,
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": self._model(model), "prompt": prompt, "n": max(1, min(n, 4)), "size": size},
                )
                return await self._parse_response(client, resp, "پاسخ تصویر نامعتبر است")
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
    ) -> list[bytes]:
        """ویرایش عکس ارسال‌شدهٔ کاربر (پیش‌فرض: /images/edits استاندارد OpenAI روی 1xai)."""
        api_key = self._api_key()
        chosen_model = self._model(model)
        base = self._base_url()
        style = self.settings.models.image_edit_style
        try:
            async with self.factory(timeout=300) as client:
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
                            "size": size,
                        },
                    )
                    return await self._parse_response(client, resp, "پاسخ ویرایش تصویر نامعتبر است")
                filename, content_type = detect_image_type(image)
                resp = await self._post(
                    client,
                    f"{base}/images/edits",
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": chosen_model, "prompt": prompt, "n": str(max(1, min(n, 4))), "size": size},
                    files={"image": (filename, image, content_type)},
                )
                return await self._parse_response(client, resp, "پاسخ ویرایش تصویر نامعتبر است")
        except ImageError:
            raise
        except Exception as exc:
            raise self._wrap_transport_error(exc, "ویرایش تصویر") from exc
