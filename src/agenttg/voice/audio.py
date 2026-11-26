"""WAV → OGG Opus conversion for Telegram voice notes (ffmpeg)."""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


async def _default_runner(args: list[str], input_bytes: bytes) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate(input_bytes)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {err[:200]!r}")
    return out


async def wav_to_ogg(wav: bytes, ffmpeg: str = "ffmpeg", runner=None) -> bytes | None:
    """بایت‌های OGG Opus؛ None یعنی ffmpeg در دسترس نیست (caller به send_audio برمی‌گردد)."""
    if runner is None:
        runner = _default_runner
        if ffmpeg != "ffmpeg":
            return None
        try:
            probe = await asyncio.create_subprocess_exec(
                ffmpeg, "-version", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await probe.wait()
            if probe.returncode != 0:
                return None
        except FileNotFoundError:
            return None
    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "wav", "-i", "pipe:0",
        "-c:a", "libopus", "-b:a", "48k",
        "-f", "ogg", "pipe:1",
    ]
    try:
        return await runner(args, wav)
    except Exception as exc:
        logger.warning("wav_to_ogg failed: %s", exc)
        return None
