"""YouTube transcript tool: fetch subtitles and summarize the video."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import xml.etree.ElementTree as ET

import httpx
from langchain_core.tools import BaseTool, tool

logger = logging.getLogger(__name__)

_YT_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?[^#\s]*v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

_INNERTUBE_PLAYER_URL = "https://www.youtube.com/youtubei/v1/player"
# Public web client key used by YouTube's own web player; InnerTube also works with this key.
_INNERTUBE_API_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
_INNERTUBE_CLIENTS = (
    {
        "name": "ANDROID",
        "version": "20.10.38",
        "client_id": "3",
        "user_agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14) gzip",
    },
    {
        "name": "IOS",
        "version": "20.10.1",
        "client_id": "5",
        "user_agent": "com.google.ios.youtube/20.10.1 (iPhone16,2; U; CPU iOS 18_1_0 like Mac OS X;)",
    },
    {
        "name": "ANDROID_VR",
        "version": "1.60.19",
        "client_id": "28",
        "user_agent": "com.google.android.apps.youtube.vr.oculus/1.60.19 (Linux; U; Android 12; en_US; Oculus Quest 3; gzip)",
    },
)
_INVIDIOUS_LIST_URL = "https://api.invidious.io/instances.json?sort_by=type,health"
_DEFAULT_INVIDIOUS_INSTANCES = ("https://yt.chocolatemoo53.com",)
_USER_AGENT_WEB = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ERROR_MESSAGES = {
    "no_captions": "❌ این ویدیو زیرنویس ندارد یا زیرنویس آن در دسترس نیست.",
    "disabled": "❌ زیرنویس این ویدیو توسط سازنده غیرفعال شده است.",
    "video_unavailable": "❌ این ویدیو در دسترس نیست (حذف‌شده، خصوصی یا محدود است).",
    "age_restricted": "❌ این ویدیو محدودیت سنی دارد و بدون ورود به حساب، زیرنویس آن در دسترس نیست.",
    "blocked": "❌ یوتیوب فعلاً درخواست را محدود کرده است (تأیید ربات)؛ چند دقیقهٔ دیگر دوباره تلاش کن.",
    "network": "❌ ارتباط با یوتیوب برقرار نشد؛ لطفاً چند لحظه بعد دوباره تلاش کن.",
    "available_languages": "❌ این ویدیو زیرنویس ندارد یا زیرنویس آن در دسترس نیست.",
    "unavailable": (
        "❌ زیرنویس این ویدیو در دسترس نیست یا ویدیو زیرنویس ندارد.\n"
        "اگر لینک درست است، چند لحظه بعد دوباره تلاش کن."
    ),
}


class TranscriptError(Exception):
    """Transcript fetch failed with a user-friendly classification."""

    def __init__(self, code: str = "unavailable", detail: str = "") -> None:
        self.code = code if code in _ERROR_MESSAGES else "unavailable"
        self.detail = detail
        super().__init__(f"{self.code}: {detail}" if detail else self.code)

    @property
    def user_message(self) -> str:
        return _ERROR_MESSAGES[self.code]


def transcript_error_message(exc: Exception) -> str:
    if isinstance(exc, TranscriptError):
        return exc.user_message
    return _ERROR_MESSAGES["unavailable"]


def extract_video_id(url: str) -> str | None:
    text = (url or "").strip()
    if _ID_RE.fullmatch(text):
        return text
    match = _YT_RE.search(text)
    return match.group(1) if match else None


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def _lang_matches(code: str, wanted: list[str]) -> bool:
    lc = (code or "").lower().replace("_", "-")
    if not lc:
        return False
    base = lc.split("-")[0]
    for lang in wanted:
        target = (lang or "").lower().replace("_", "-")
        if not target:
            continue
        if lc == target or base == target.split("-")[0]:
            return True
    return False


_TIMESTAMP_RE = re.compile(
    r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{1,3})"
)


def _ts_to_seconds(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    return (
        int(hours or 0) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis.ljust(3, "0")[:3]) / 1000.0
    )


def _parse_vtt(raw: str) -> list[dict]:
    segments: list[dict] = []
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        match = _TIMESTAMP_RE.search(lines[i])
        if not match:
            i += 1
            continue
        groups = match.groups()
        start = _ts_to_seconds(*groups[:4])
        end = _ts_to_seconds(*groups[4:])
        i += 1
        parts: list[str] = []
        while i < len(lines) and lines[i].strip():
            cue = lines[i].strip()
            if _TIMESTAMP_RE.search(cue):
                break
            cue = re.sub(r"<[^>]+>", "", cue)
            parts.append(html.unescape(cue))
            i += 1
        text_out = _clean_text(" ".join(parts))
        if text_out:
            segments.append({"text": text_out, "start": start, "duration": max(0.0, end - start)})
    return segments


def _parse_json3(raw: str) -> list[dict]:
    try:
        payload = json.loads(raw)
    except Exception:
        return []
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        return []
    segments: list[dict] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        text = _clean_text(
            "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict))
        )
        if not text:
            continue
        try:
            start = float(event.get("tStartMs") or 0) / 1000.0
            duration = float(event.get("dDurationMs") or 0) / 1000.0
        except (TypeError, ValueError):
            continue
        segments.append({"text": text, "start": start, "duration": duration})
    return segments


def _parse_xml(raw: str) -> list[dict]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    segments: list[dict] = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "p" and node.get("t") is not None:
            try:
                start = float(node.get("t") or 0) / 1000.0
                duration = float(node.get("d") or 0) / 1000.0
            except ValueError:
                continue
            text = _clean_text("".join(node.itertext()))
            if text:
                segments.append({"text": text, "start": start, "duration": duration})
        elif tag == "text" and node.get("start") is not None:
            try:
                start = float(node.get("start") or 0)
                duration = float(node.get("dur") or 0)
            except ValueError:
                continue
            text = _clean_text("".join(node.itertext()))
            if text:
                segments.append({"text": text, "start": start, "duration": duration})
    segments.sort(key=lambda item: item["start"])
    return segments


def parse_timedtext(content: str) -> list[dict]:
    """Parse YouTube timedtext responses (XML v1/v3, JSON3, VTT/SRT)."""
    raw = (content or "").lstrip("\ufeff").strip()
    if not raw:
        return []
    if raw.startswith("{"):
        return _parse_json3(raw)
    if raw.startswith("WEBVTT") or "-->" in raw:
        return _parse_vtt(raw)
    if raw.startswith("<"):
        return _parse_xml(raw)
    return []


def _fetched_to_segments(fetched) -> list[dict]:
    segments: list[dict] = []
    for seg in fetched or []:
        if isinstance(seg, dict):
            text = seg.get("text")
            start = seg.get("start", 0)
            duration = seg.get("duration", 0)
        else:
            text = getattr(seg, "text", "")
            start = getattr(seg, "start", 0)
            duration = getattr(seg, "duration", 0)
        cleaned = _clean_text(str(text or ""))
        if not cleaned:
            continue
        try:
            segments.append(
                {
                    "text": cleaned,
                    "start": float(start or 0),
                    "duration": float(duration or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    return segments


def _order_library_transcripts(transcripts, langs: list[str]):
    def rank(item):
        index, transcript = item
        code = str(getattr(transcript, "language_code", "") or "")
        lang_rank = next(
            (i for i, lang in enumerate(langs) if _lang_matches(code, [lang])),
            len(langs) + 1,
        )
        generated = 1 if getattr(transcript, "is_generated", False) else 0
        return (lang_rank, generated, index)

    return [transcript for _, transcript in sorted(enumerate(transcripts), key=rank)]


def _fetch_with_library(video_id: str, langs: list[str], proxy: str | None = None) -> list[dict]:
    from youtube_transcript_api import YouTubeTranscriptApi

    api_kwargs = {}
    if proxy:
        try:
            from youtube_transcript_api.proxies import GenericProxyConfig

            api_kwargs["proxy_config"] = GenericProxyConfig(http_url=proxy, https_url=proxy)
        except Exception:
            api_kwargs = {}
    try:
        api = YouTubeTranscriptApi(**api_kwargs)
    except TypeError:
        api = YouTubeTranscriptApi()
    errors: list[Exception] = []
    try:
        fetched = api.fetch(video_id, languages=langs)
        segments = _fetched_to_segments(fetched)
        if segments:
            return segments
    except Exception as exc:
        errors.append(exc)
    if hasattr(api, "list"):
        try:
            transcripts = _order_library_transcripts(list(api.list(video_id)), langs)
        except Exception as exc:
            errors.append(exc)
            transcripts = []
        for transcript in transcripts:
            try:
                segments = _fetched_to_segments(transcript.fetch())
                if segments:
                    return segments
            except Exception as exc:
                errors.append(exc)
    if errors:
        raise errors[-1]
    return []


def _classify_library_error(exc: Exception) -> str:
    name = type(exc).__name__
    if name == "TranscriptsDisabled":
        return "disabled"
    if name == "NoTranscriptFound":
        return "no_captions"
    if name == "VideoUnavailable":
        return "video_unavailable"
    if name == "VideoUnplayable":
        return "age_restricted" if "age" in str(exc).lower() else "video_unavailable"
    if name == "AgeRestricted":
        return "age_restricted"
    if name == "InvalidVideoId":
        return "unavailable"
    if name in {
        "RequestBlocked",
        "IpBlocked",
        "PoTokenRequired",
        "YouTubeRequestFailed",
        "YouTubeDataUnparsable",
        "FailedToCreateConsentCookie",
    }:
        return "blocked"
    text = str(exc).lower()
    if "disabled" in text:
        return "disabled"
    if "no transcript" in text:
        return "no_captions"
    if "blocked" in text or "po token" in text or "not a bot" in text or "sign in" in text:
        return "blocked"
    if "timed out" in text or "timeout" in text or "connection" in text:
        return "network"
    return "unavailable"


def _select_caption_track(tracks, langs: list[str]) -> dict | None:
    if not isinstance(tracks, list) or not tracks:
        return None
    items = [track for track in tracks if isinstance(track, dict) and track.get("baseUrl")]
    if not items:
        return None
    matching = [
        track
        for track in items
        if _lang_matches(str(track.get("languageCode") or track.get("lang") or ""), langs)
    ]
    pool = matching or items
    manual = [track for track in pool if str(track.get("kind") or "").lower() != "asr"]
    chosen_pool = manual or pool
    return chosen_pool[0] if chosen_pool else None


def _player_body(client_cfg: dict, video_id: str) -> dict:
    return {
        "context": {
            "client": {
                "clientName": client_cfg["name"],
                "clientVersion": client_cfg["version"],
                "hl": "en",
                "gl": "US",
                "userAgent": client_cfg["user_agent"],
            }
        },
        "videoId": video_id,
        "contentCheckOk": True,
        "racyCheckOk": True,
    }


async def _get_timedtext_text(client: httpx.AsyncClient, url: str, user_agent: str) -> str:
    resp = await client.get(
        url,
        headers={"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.9"},
        timeout=12.0,
    )
    if resp.status_code != 200:
        return ""
    return resp.text or ""


async def _fetch_timedtext(client: httpx.AsyncClient, base_url: str, user_agent: str) -> list[dict]:
    try:
        raw = await _get_timedtext_text(client, base_url, user_agent)
    except Exception:
        raw = ""
    segments = parse_timedtext(raw)
    if segments:
        return segments
    if "fmt=" in base_url:
        alt = re.sub(r"fmt=[^&]+", "fmt=json3", base_url)
    else:
        alt = base_url + ("&" if "?" in base_url else "?") + "fmt=json3"
    if alt != base_url:
        try:
            raw = await _get_timedtext_text(client, alt, user_agent)
        except Exception:
            return []
        return parse_timedtext(raw)
    return []


def _pick_error(codes: list[str]) -> str:
    priority = (
        "video_unavailable",
        "disabled",
        "age_restricted",
        "no_captions",
        "blocked",
        "network",
        "unavailable",
    )
    for code in priority:
        if code in codes:
            return code
    return "unavailable"


async def _fetch_innertube(
    client: httpx.AsyncClient, video_id: str, langs: list[str]
) -> list[dict]:
    errors: list[str] = []
    details: list[str] = []
    for cfg in _INNERTUBE_CLIENTS:
        url = f"{_INNERTUBE_PLAYER_URL}?key={_INNERTUBE_API_KEY}&prettyPrint=false"
        headers = {
            "Content-Type": "application/json",
            "User-Agent": cfg["user_agent"],
            "X-YouTube-Client-Name": cfg["client_id"],
            "X-YouTube-Client-Version": cfg["version"],
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://www.youtube.com",
        }
        try:
            resp = await client.post(
                url,
                headers=headers,
                json=_player_body(cfg, video_id),
                timeout=8.0,
            )
        except httpx.TimeoutException:
            errors.append("network")
            details.append(f"{cfg['name']}: timeout")
            continue
        except httpx.HTTPError as exc:
            errors.append("network")
            details.append(f"{cfg['name']}: {type(exc).__name__}")
            continue
        if resp.status_code >= 400:
            errors.append("blocked" if resp.status_code in (403, 429) else "network")
            details.append(f"{cfg['name']}: HTTP {resp.status_code}")
            continue
        try:
            payload = resp.json()
        except Exception:
            errors.append("unavailable")
            details.append(f"{cfg['name']}: invalid json")
            continue
        if not isinstance(payload, dict):
            errors.append("unavailable")
            details.append(f"{cfg['name']}: empty payload")
            continue
        playability = payload.get("playabilityStatus")
        if not isinstance(playability, dict):
            playability = {}
        status = str(playability.get("status") or "").upper()
        reason = str(playability.get("reason") or "")
        captions = payload.get("captions")
        renderer = captions.get("playerCaptionsTracklistRenderer") if isinstance(captions, dict) else None
        tracks = renderer.get("captionTracks") if isinstance(renderer, dict) else None
        if isinstance(tracks, list) and tracks:
            track = _select_caption_track(tracks, langs)
            if track is not None:
                base_url = str(track.get("baseUrl") or "")
                segments = await _fetch_timedtext(client, base_url, cfg["user_agent"])
                if segments:
                    return segments
                details.append(f"{cfg['name']}: empty timedtext")
                errors.append("blocked" if "exp=xpe" in base_url else "unavailable")
                continue
        if status in ("", "OK") and not tracks:
            errors.append("no_captions")
            details.append(f"{cfg['name']}: no caption tracks")
            continue
        if status == "LOGIN_REQUIRED":
            lower = reason.lower()
            errors.append("age_restricted" if "age" in lower else "blocked")
            details.append(f"{cfg['name']}: {status} {reason[:80]}")
            continue
        if status in ("ERROR", "UNPLAYABLE"):
            errors.append("video_unavailable")
            details.append(f"{cfg['name']}: {status} {reason[:80]}")
            break
        errors.append("unavailable")
        details.append(f"{cfg['name']}: {status} {reason[:80]}")
    raise TranscriptError(_pick_error(errors), "; ".join(details)[:400])


def _invidious_instances_from_list(payload) -> list[str]:
    if not isinstance(payload, list):
        return []
    preferred: list[str] = []
    others: list[str] = []
    for entry in payload:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        host, info = entry[0], entry[1]
        if not isinstance(host, str) or not host or not isinstance(info, dict):
            continue
        if info.get("type") != "https" or info.get("api") is False:
            continue
        base = f"https://{host}".rstrip("/")
        if info.get("api") is True:
            preferred.append(base)
        else:
            others.append(base)
    return preferred + others


async def _candidate_invidious_instances(
    client: httpx.AsyncClient, configured: list[str] | None
) -> list[str]:
    if configured:
        return [str(item).strip().rstrip("/") for item in configured if str(item).strip()]
    candidates: list[str] = []
    try:
        resp = await client.get(
            _INVIDIOUS_LIST_URL,
            headers={"User-Agent": _USER_AGENT_WEB},
            timeout=6.0,
        )
        if resp.status_code == 200:
            candidates = _invidious_instances_from_list(resp.json())
    except Exception:
        candidates = []
    for default in _DEFAULT_INVIDIOUS_INSTANCES:
        if default not in candidates:
            candidates.append(default)
    return candidates[:5]


def _select_invidious_caption(captions, langs: list[str]) -> dict | None:
    items = [item for item in captions if isinstance(item, dict)]
    if not items:
        return None
    matching = [
        item
        for item in items
        if _lang_matches(str(item.get("languageCode") or ""), langs)
    ]
    pool = matching or items
    manual = [item for item in pool if "auto" not in str(item.get("label") or "").lower()]
    chosen_pool = manual or pool
    chosen = chosen_pool[0]
    return chosen if (chosen.get("label") or chosen.get("url")) else None


async def _fetch_invidious(
    client: httpx.AsyncClient,
    video_id: str,
    langs: list[str],
    configured: list[str] | None = None,
) -> list[dict]:
    details: list[str] = []
    for base in await _candidate_invidious_instances(client, configured):
        try:
            resp = await client.get(
                f"{base}/api/v1/captions/{video_id}",
                headers={"User-Agent": _USER_AGENT_WEB},
                timeout=7.0,
            )
        except Exception as exc:
            details.append(f"{base}: {type(exc).__name__}")
            continue
        if resp.status_code != 200:
            details.append(f"{base}: HTTP {resp.status_code}")
            continue
        try:
            payload = resp.json()
        except Exception:
            details.append(f"{base}: invalid json")
            continue
        captions = payload.get("captions") if isinstance(payload, dict) else None
        if not isinstance(captions, list) or not captions:
            details.append(f"{base}: no captions")
            continue
        caption = _select_invidious_caption(captions, langs)
        if caption is None:
            continue
        label = caption.get("label")
        caption_url = caption.get("url")
        try:
            if label:
                resp2 = await client.get(
                    f"{base}/api/v1/captions/{video_id}",
                    params={"label": label},
                    headers={"User-Agent": _USER_AGENT_WEB},
                    timeout=7.0,
                )
            elif isinstance(caption_url, str):
                url = caption_url if caption_url.startswith("http") else f"{base}{caption_url}"
                resp2 = await client.get(
                    url, headers={"User-Agent": _USER_AGENT_WEB}, timeout=7.0
                )
            else:
                continue
        except Exception as exc:
            details.append(f"{base}: {type(exc).__name__}")
            continue
        if resp2.status_code != 200:
            details.append(f"{base}: caption HTTP {resp2.status_code}")
            continue
        segments = parse_timedtext(resp2.text)
        if segments:
            return segments
        details.append(f"{base}: empty vtt")
    if details:
        logger.info("invidious fallback failed for %s: %s", video_id, "; ".join(details)[:240])
    return []


async def fetch_transcript(
    video_id: str,
    languages: list[str] | None = None,
    *,
    proxy: str | None = None,
    invidious_instances: list[str] | None = None,
    use_invidious: bool = True,
) -> list[dict]:
    """Fetch transcript segments: youtube-transcript-api → InnerTube → Invidious fallback."""
    video_id = (video_id or "").strip()
    if not _ID_RE.fullmatch(video_id):
        raise TranscriptError("unavailable", "invalid video id")
    langs = languages or ["fa", "en"]
    proxy_url = proxy or os.environ.get("YOUTUBE_PROXY_URL") or None

    lib_error: Exception | None = None
    try:
        segments = await asyncio.wait_for(
            asyncio.to_thread(_fetch_with_library, video_id, langs, proxy_url),
            timeout=14,
        )
        if segments:
            return segments
    except Exception as exc:
        lib_error = exc
    lib_code = _classify_library_error(lib_error) if lib_error is not None else "no_captions"

    client_kwargs: dict = {
        "timeout": httpx.Timeout(15.0, connect=8.0),
        "follow_redirects": True,
        "headers": {"Accept-Language": "en-US,en;q=0.9"},
    }
    if proxy_url:
        client_kwargs["proxy"] = proxy_url

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            inner_error: TranscriptError | None = None
            try:
                segments = await _fetch_innertube(client, video_id, langs)
                if segments:
                    return segments
            except TranscriptError as exc:
                inner_error = exc
            except Exception as exc:
                inner_error = TranscriptError("network", f"innertube: {type(exc).__name__}")

            if inner_error is not None and inner_error.code in {
                "video_unavailable",
                "age_restricted",
            }:
                raise inner_error
            if inner_error is not None and inner_error.code == "no_captions":
                if lib_code == "disabled":
                    raise TranscriptError("disabled", inner_error.detail)
                raise inner_error

            if use_invidious and lib_code not in {"disabled", "video_unavailable", "age_restricted"}:
                try:
                    segments = await _fetch_invidious(
                        client, video_id, langs, invidious_instances
                    )
                    if segments:
                        return segments
                except Exception as exc:
                    logger.info("invidious fallback error for %s: %s", video_id, type(exc).__name__)

            if lib_code in {
                "video_unavailable",
                "disabled",
                "age_restricted",
                "no_captions",
            }:
                raise TranscriptError(lib_code, str(lib_error)[:200] if lib_error else "")
            code = inner_error.code if inner_error is not None else lib_code
            if code == "unavailable" and lib_code == "blocked":
                code = "blocked"
            detail = (inner_error.detail if inner_error is not None else "") or (
                str(lib_error)[:200] if lib_error else ""
            )
            raise TranscriptError(code, detail)
    except TranscriptError:
        raise
    except httpx.TimeoutException as exc:
        raise TranscriptError("network", "timeout") from exc
    except httpx.HTTPError as exc:
        raise TranscriptError("network", type(exc).__name__) from exc
    except Exception as exc:
        raise TranscriptError("unavailable", type(exc).__name__) from exc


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


def youtube_tools(
    *,
    transcript_fetcher=fetch_transcript,
    summarizer=None,
    proxy: str | None = None,
    invidious_instances: list[str] | None = None,
) -> list[BaseTool]:
    async def _fetch(video_id: str, languages: list[str]) -> list[dict]:
        if transcript_fetcher is fetch_transcript:
            return await fetch_transcript(
                video_id,
                languages,
                proxy=proxy,
                invidious_instances=invidious_instances,
            )
        return await transcript_fetcher(video_id, languages)

    @tool
    async def summarize_youtube(url: str, lang: str = "") -> str:
        """محتوای ویدیوی یوتیوب را از زیرنویس می‌خواند و خلاصه می‌کند. ورودی: لینک ویدیو (youtube.com/watch?v=... یا youtu.be/...)."""
        video_id = extract_video_id(url)
        if not video_id:
            return "⚠️ لینک یوتیوب معتبر نیست. یک لینک مثل https://youtu.be/... بفرست."
        languages = [lang] if lang else ["fa", "en"]
        try:
            segments = await _fetch(video_id, languages)
        except Exception as exc:
            logger.warning("youtube tool transcript fetch failed for %s: %s", video_id, exc)
            return transcript_error_message(exc)
        text = transcript_text(segments)
        if not text:
            return "❌ این ویدیو زیرنویس ندارد یا زیرنویس آن خالی است."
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
