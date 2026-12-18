"""Image generation/editing via 1xai OpenAI-compatible /images endpoints."""
from __future__ import annotations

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

    async def _parse_response(self, client: httpx.AsyncClient, resp: httpx.Response, error_text: str) -> list[bytes]:
        resp.raise_for_status()
        images = []
        for item in resp.json().get("data", []):
            if "b64_json" in item:
                images.append(base64.b64decode(item["b64_json"]))
            elif "url" in item:
                image = await client.get(item["url"])
                image.raise_for_status()
                images.append(image.content)
        if not images:
            raise ImageError(error_text)
        return images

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
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": self._model(model), "prompt": prompt, "n": max(1, min(n, 4)), "size": size},
                )
                return await self._parse_response(client, resp, "پاسخ تصویر نامعتبر است")
        except ImageError:
            raise
        except Exception as exc:
            raise ImageError(f"تولید تصویر ناموفق بود: {type(exc).__name__}") from exc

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
                    resp = await client.post(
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
                resp = await client.post(
                    f"{base}/images/edits",
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": chosen_model, "prompt": prompt, "n": str(max(1, min(n, 4))), "size": size},
                    files={"image": (filename, image, content_type)},
                )
                return await self._parse_response(client, resp, "پاسخ ویرایش تصویر نامعتبر است")
        except ImageError:
            raise
        except Exception as exc:
            raise ImageError(f"ویرایش تصویر ناموفق بود: {type(exc).__name__}") from exc
