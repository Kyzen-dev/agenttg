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

    async def generate(self, prompt: str, model: str = "gpt-image-2.5", size: str = "512x512", n: int = 1) -> list[bytes]:
        api_key = os.environ.get("HYPER_API_KEY") or ""
        if not api_key:
            raise ImageError("کلید HyperAPI تنظیم نشده است")
        url = f"{self.settings.models.base_url.rstrip('/')}/images/generations"
        try:
            async with self.factory(timeout=180) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "prompt": prompt, "n": max(1, min(n, 4)), "size": size},
                )
                resp.raise_for_status()
                data = resp.json()["data"]
                images = []
                for item in data:
                    if "b64_json" in item:
                        images.append(base64.b64decode(item["b64_json"]))
                    elif "url" in item:
                        image = await client.get(item["url"])
                        image.raise_for_status()
                        images.append(image.content)
                if not images:
                    raise ImageError("پاسخ تصویر نامعتبر است")
                return images
        except ImageError:
            raise
        except Exception as exc:
            raise ImageError(f"تولید تصویر ناموفق بود: {type(exc).__name__}") from exc

    async def edit(
        self,
        image: bytes,
        prompt: str,
        model: str = "gpt-image-2.5",
        size: str = "512x512",
        n: int = 1,
    ) -> list[bytes]:
        """ویرایش عکس ارسالشدهٔ کاربر از طریق image-to-image در /images/generations."""
        api_key = os.environ.get("HYPER_API_KEY") or ""
        if not api_key:
            raise ImageError("کلید HyperAPI تنظیم نشده است")
        data_url = "data:image/png;base64," + base64.b64encode(image).decode()
        url = f"{self.settings.models.base_url.rstrip('/')}/images/generations"
        try:
            async with self.factory(timeout=180) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "input_references": [data_url],
                        "prompt": prompt,
                        "n": max(1, min(n, 4)),
                        "size": size,
                    },
                )
                resp.raise_for_status()
                images = []
                for item in resp.json()["data"]:
                    if "b64_json" in item:
                        images.append(base64.b64decode(item["b64_json"]))
                    elif "url" in item:
                        img = await client.get(item["url"])
                        img.raise_for_status()
                        images.append(img.content)
                if not images:
                    raise ImageError("پاسخ ویرایش تصویر نامعتبر است")
                return images
        except ImageError:
            raise
        except Exception as exc:
            raise ImageError(f"ویرایش تصویر ناموفق بود: {type(exc).__name__}") from exc
