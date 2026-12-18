"""YouTube transcript tool: fetch subtitles and summarize the video."""
from __future__ import annotations

import asyncio
import re

from langchain_core.tools import BaseTool, tool

_YT_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?[^#\s]*v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video_id(url: str) -> str | None:
    text = (url or "").strip()
    if _ID_RE.fullmatch(text):
        return text
    match = _YT_RE.search(text)
    return match.group(1) if match else None


async def fetch_transcript(video_id: str, languages: list[str] | None = None) -> list[dict]:
    """Fetch transcript segments via youtube-transcript-api in a worker thread."""
    langs = languages or ["fa", "en"]

    def _segments(fetched) -> list[dict]:
        return [
            {"text": seg.text, "start": seg.start, "duration": seg.duration}
            for seg in fetched
        ]

    def _load() -> list[dict]:
        from youtube_transcript_api import YouTubeTranscriptApi

        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            try:
                return _segments(api.fetch(video_id, languages=langs))
            except Exception:
                # Fallback: any manually-created subtitle, then any generated one.
                if hasattr(api, "list"):
                    transcripts = list(api.list(video_id))
                    chosen = next(
                        (t for t in transcripts if getattr(t, "language_code", "") in langs),
                        transcripts[0] if transcripts else None,
                    )
                    if chosen is not None:
                        return _segments(chosen.fetch())
                raise
        return YouTubeTranscriptApi.get_transcript(video_id, languages=langs)

    return await asyncio.wait_for(asyncio.to_thread(_load), timeout=30)


def transcript_text(segments: list[dict], max_chars: int = 16000) -> str:
    parts: list[str] = []
    total = 0
    for segment in segments or []:
        text = str(segment.get("text", "")).replace("\n", " ").strip()
        if not text:
            continue
        if total + len(text) > max_chars:
            remaining = max_chars - total
            if remaining > 0:
                parts.append(text[:remaining])
            break
        parts.append(text)
        total += len(text) + 1
    return " ".join(parts).strip()[:max_chars]


def timed_transcript_text(segments: list[dict], max_chars: int = 16000) -> str:
    """Transcript lines prefixed with [mm:ss] timestamps for time-aware summaries."""
    lines: list[str] = []
    total = 0
    for segment in segments or []:
        text = str(segment.get("text", "")).replace("\n", " ").strip()
        if not text:
            continue
        start = int(float(segment.get("start") or 0))
        line = f"[{start // 60:02d}:{start % 60:02d}] {text}"
        if total + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)[:max_chars]


def youtube_tools(*, transcript_fetcher=fetch_transcript, summarizer=None) -> list[BaseTool]:
    @tool
    async def summarize_youtube(url: str, lang: str = "") -> str:
        """محتوای ویدیوی یوتیوب را از زیرنویس می‌خواند و خلاصه می‌کند. ورودی: لینک ویدیو (youtube.com/watch?v=... یا youtu.be/...)."""
        video_id = extract_video_id(url)
        if not video_id:
            return "⚠️ لینک یوتیوب معتبر نیست. یک لینک مثل https://youtu.be/... بفرست."
        languages = [lang] if lang else ["fa", "en"]
        try:
            segments = await transcript_fetcher(video_id, languages)
        except Exception:
            return "❌ زیرنویس این ویدیو در دسترس نیست (شاید زیرنویس ندارد یا دسترسی محدود است)."
        text = transcript_text(segments)
        if not text:
            return "❌ زیرنویس این ویدیو خالی بود."
        if summarizer is not None:
            try:
                from langchain_core.messages import HumanMessage, SystemMessage

                response = await summarizer.ainvoke(
                    [
                        SystemMessage(
                            "متن زیرنویس ویدیو را به فارسی، کوتاه و ساخت‌یافته (تیتر و چند نکته) خلاصه کن. "
                            "فقط از محتوای داده‌شده استفاده کن."
                        ),
                        HumanMessage(text),
                    ]
                )
                content = getattr(response, "content", "")
                if isinstance(content, list):
                    content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                if (content or "").strip():
                    return f"📺 خلاصهٔ ویدیو:\n{content.strip()}"
            except Exception:
                pass
        return f"📺 متن ویدیو:\n{text[:4000]}"

    return [summarize_youtube]
