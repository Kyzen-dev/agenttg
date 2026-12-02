"""Image generation via HyperAPI OpenAI-compatible /images/generations."""
from __future__ import annotations

import base64
import os

import httpx

from agenttg.config import Settings


class ImageError(Exception):
    """تولید تصویر ناموفق بود."""


class ImageClient:
    def __init__(self, settings: Settings, client_factory=httpx.AsyncClient) -> None:
        self.settings = settings
        self.factory = client_factory

    async def generate(self, prompt: str, model: str = "gpt-image-2.5", size: str = "512x512") -> bytes:
        api_key = os.environ.get("HYPER_API_KEY") or ""
        if not api_key:
            raise ImageError("کلید HyperAPI تنظیم نشده است")
        url = f"{self.settings.models.base_url.rstrip('/')}/images/generations"
        try:
            async with self.factory(timeout=180) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "prompt": prompt, "n": 1, "size": size},
                )
                resp.raise_for_status()
                data = resp.json()["data"][0]
                if "b64_json" in data:
                    return base64.b64decode(data["b64_json"])
                if "url" in data:
                    image = await client.get(data["url"])
                    image.raise_for_status()
                    return image.content
        except Exception as exc:
            raise ImageError(f"تولید تصویر ناموفق بود: {type(exc).__name__}") from exc
        raise ImageError("پاسخ تصویر نامعتبر است")
