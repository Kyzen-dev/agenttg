"""HTTP client for the Cilla voice service (STT + TTS). No Cilla code imports."""
from __future__ import annotations

from pathlib import Path

import httpx


class VoiceUnavailableError(Exception):
    """سرویس صوتی Cilla در دسترس نیست یا خطا داد."""


class CillaVoiceClient:
    def __init__(self, base_url: str, client_factory=httpx.AsyncClient) -> None:
        self._base = base_url.rstrip("/")
        self._client_factory = client_factory

    async def transcribe(self, path: Path) -> str:
        try:
            async with self._client_factory(timeout=120) as client:
                with open(path, "rb") as fh:
                    resp = await client.post(f"{self._base}/api/stt", files={"file": (path.name, fh)})
                resp.raise_for_status()
                return (resp.json().get("text") or "").strip()
        except Exception as exc:
            raise VoiceUnavailableError(str(exc)) from exc

    async def synthesize(self, text: str, model: str = "lite", voice: str = "parisa.wav") -> bytes:
        try:
            async with self._client_factory(timeout=300) as client:
                resp = await client.post(
                    f"{self._base}/api/tts/stream",
                    data={"text": text, "model": model, "voice": voice},
                )
                resp.raise_for_status()
                return resp.content
        except Exception as exc:
            raise VoiceUnavailableError(str(exc)) from exc

    async def status(self) -> dict:
        async with self._client_factory(timeout=10) as client:
            resp = await client.get(f"{self._base}/api/status")
            resp.raise_for_status()
            return resp.json()

    async def history(self, limit: int = 30) -> list[dict]:
        try:
            async with self._client_factory(timeout=15) as client:
                resp = await client.get(f"{self._base}/api/history", params={"limit": limit})
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:
            raise VoiceUnavailableError(str(exc)) from exc
