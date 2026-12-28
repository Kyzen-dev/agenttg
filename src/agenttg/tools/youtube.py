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
# Known working public fallback instances. They must stay first (public instance lists change often).
_DEFAULT_INVIDIOUS_INSTANCES = ("https://yt.chocolatemoo53.com",)
_MAX_INVIDIOUS_CANDIDATES = 8
_THIRD_PARTY_TRANSCRIPT_URL = "https://transcribeyoutube.com/api/transcript"
_MAX_THIRD_PARTY_SEGMENTS = 4000
_MAX_THIRD_PARTY_CHARS = 120_000
# transcribeyoutube allows only 5 requests/minute per IP, so wait a little for
# InnerTube/Invidious before spending a request; if those finish empty we start it at once.
_THIRD_PARTY_GRACE_SECONDS = 3.0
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
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, TimeoutError, ConnectionError)):
        return _ERROR_MESSAGES["network"]
    code = _classify_library_error(exc)
    return _ERROR_MESSAGES.get(code, _ERROR_MESSAGES["unavailable"])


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


def _language_rank(code: str, langs: list[str]) -> int:
    for index, lang in enumerate(langs):
        if _lang_matches(code, [lang]):
            return index
    return len(langs)


def _rank_caption_tracks(tracks, langs: list[str]) -> list[dict]:
    if not isinstance(tracks, list):
        return []
    items = [track for track in tracks if isinstance(track, dict) and track.get("baseUrl")]
    if not items:
        return []
    return sorted(
        items,
        key=lambda track: (
            _language_rank(str(track.get("languageCode") or track.get("lang") or ""), langs),
            1 if str(track.get("kind") or "").lower() == "asr" else 0,
        ),
    )


def _select_caption_track(tracks, langs: list[str]) -> dict | None:
    ranked = _rank_caption_tracks(tracks, langs)
    return ranked[0] if ranked else None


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
        timeout=8.0,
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
                timeout=5.0,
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
            ranked_tracks = _rank_caption_tracks(tracks, langs)
            if ranked_tracks:
                for track in ranked_tracks[:2]:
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
            # Another client may still return captions for this video; try the remaining clients.
            continue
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


def _dedupe_urls(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        value = str(item or "").strip().rstrip("/")
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _rank_invidious_captions(captions, langs: list[str]) -> list[dict]:
    items = [item for item in captions if isinstance(item, dict)]
    eligible = [item for item in items if item.get("label") or item.get("url")]
    if not eligible:
        return []

    def rank(item: dict) -> tuple[int, int]:
        code = str(item.get("languageCode") or item.get("lang") or "")
        label = str(item.get("label") or "").lower()
        auto = "auto" in label or "asr" in label
        return (_language_rank(code, langs), 1 if auto else 0)

    return sorted(eligible, key=rank)


def _select_invidious_caption(captions, langs: list[str]) -> dict | None:
    ranked = _rank_invidious_captions(captions, langs)
    return ranked[0] if ranked else None


async def _fetch_invidious_candidate(
    client: httpx.AsyncClient,
    base: str,
    video_id: str,
    langs: list[str],
) -> list[dict]:
    try:
        resp = await client.get(
            f"{base}/api/v1/captions/{video_id}",
            headers={"User-Agent": _USER_AGENT_WEB},
            timeout=5.0,
        )
    except Exception as exc:
        logger.debug("invidious %s list error for %s: %s", base, video_id, type(exc).__name__)
        return []
    if resp.status_code != 200:
        logger.debug("invidious %s list HTTP %s for %s", base, resp.status_code, video_id)
        return []
    try:
        payload = resp.json()
    except Exception:
        return []
    captions = payload.get("captions") if isinstance(payload, dict) else None
    if not isinstance(captions, list) or not captions:
        return []
    ranked = _rank_invidious_captions(captions, langs)
    for caption in ranked[:2]:
        label = caption.get("label")
        caption_url = caption.get("url")
        attempts: list[dict] = []
        if label:
            attempts.append({"params": {"label": label}})
        if isinstance(caption_url, str) and caption_url:
            url = caption_url if caption_url.startswith("http") else f"{base}{caption_url}"
            attempts.append({"url": url})
        for attempt in attempts[:2]:
            try:
                if "url" in attempt:
                    resp2 = await client.get(
                        attempt["url"],
                        headers={"User-Agent": _USER_AGENT_WEB},
                        timeout=5.0,
                    )
                else:
                    resp2 = await client.get(
                        f"{base}/api/v1/captions/{video_id}",
                        params=attempt["params"],
                        headers={"User-Agent": _USER_AGENT_WEB},
                        timeout=5.0,
                    )
            except Exception as exc:
                logger.debug(
                    "invidious %s caption error for %s: %s", base, video_id, type(exc).__name__
                )
                continue
            if resp2.status_code != 200:
                continue
            segments = parse_timedtext(resp2.text)
            if segments:
                return segments
    return []


async def _race_invidious_bases(
    client: httpx.AsyncClient,
    bases: list[str],
    video_id: str,
    langs: list[str],
    timeout: float = 10.0,
) -> list[dict]:
    bases = _dedupe_urls(bases)[:_MAX_INVIDIOUS_CANDIDATES]
    if not bases:
        return []
    tasks = {
        asyncio.create_task(_fetch_invidious_candidate(client, base, video_id, langs))
        for base in bases
    }
    pending = set(tasks)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while pending:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            done, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                break
            for task in done:
                try:
                    segments = task.result()
                except Exception:
                    continue
                if segments:
                    return segments
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    return []


async def _public_invidious_instances(client: httpx.AsyncClient) -> list[str]:
    try:
        resp = await client.get(
            _INVIDIOUS_LIST_URL,
            headers={"User-Agent": _USER_AGENT_WEB},
            timeout=4.0,
        )
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    try:
        return _invidious_instances_from_list(resp.json())
    except Exception:
        return []


async def _fetch_invidious(
    client: httpx.AsyncClient,
    video_id: str,
    langs: list[str],
    configured: list[str] | None = None,
) -> list[dict]:
    # Configured instances are an explicit override; otherwise try the known default
    # immediately (public lists are slow and most listed instances are dead).
    if configured:
        return await _race_invidious_bases(client, configured, video_id, langs)
    defaults = list(_DEFAULT_INVIDIOUS_INSTANCES)
    segments = await _race_invidious_bases(client, defaults, video_id, langs, timeout=7.0)
    if segments:
        return segments
    public = await _public_invidious_instances(client)
    default_set = set(_dedupe_urls(defaults))
    extras = [base for base in public if base not in default_set]
    if not extras:
        return []
    segments = await _race_invidious_bases(client, extras, video_id, langs, timeout=8.0)
    if not segments:
        logger.info("invidious fallback returned no captions for %s", video_id)
    return segments


def _third_party_error_code(error: str) -> str:
    upper = (error or "").strip().upper()
    if any(token in upper for token in ("NO_CAPTIONS", "NO_TRANSCRIPT", "CAPTIONS_DISABLED")):
        return "no_captions"
    if any(token in upper for token in ("AUTOMATED", "BOT", "BLOCK", "RATE", "LIMIT", "FORBIDDEN")):
        return "blocked"
    return "unavailable"


def _parse_third_party_payload(payload) -> tuple[list[dict], str]:
    """Parse transcribeyoutube-style payloads into normalized segments + error code."""
    if not isinstance(payload, dict):
        return [], "unavailable"
    if payload.get("ok") is False:
        return [], _third_party_error_code(str(payload.get("error") or payload.get("message") or ""))
    raw = payload.get("transcript")
    if not isinstance(raw, list):
        raw = payload.get("segments") or payload.get("captions")
    if isinstance(raw, str) and raw.strip():
        return [{"text": _clean_text(raw), "start": 0.0, "duration": 2.0}], ""
    if not isinstance(raw, list):
        return [], "no_captions"
    segments: list[dict] = []
    total_chars = 0
    for item in raw[:_MAX_THIRD_PARTY_SEGMENTS]:
        if isinstance(item, str):
            text = _clean_text(item)
            if text:
                segments.append({"text": text, "start": 0.0, "duration": 2.0})
                total_chars += len(text)
            if total_chars >= _MAX_THIRD_PARTY_CHARS:
                break
            continue
        if not isinstance(item, dict):
            continue
        text = _clean_text(str(item.get("text") or item.get("content") or item.get("utf8") or ""))
        if not text:
            continue
        try:
            if "tStartMs" in item:
                start = float(item.get("tStartMs") or 0) / 1000.0
            else:
                start = float(item.get("start", item.get("offset", 0)) or 0)
            if "dDurationMs" in item:
                duration = float(item.get("dDurationMs") or 0) / 1000.0
            else:
                duration = float(item.get("dur", item.get("duration", 0)) or 0)
        except (TypeError, ValueError):
            continue
        segments.append({"text": text, "start": start, "duration": duration})
        total_chars += len(text)
        if total_chars >= _MAX_THIRD_PARTY_CHARS:
            break
    if segments:
        return segments, ""
    return [], "no_captions"


async def _fetch_third_party(
    client: httpx.AsyncClient, video_id: str, langs: list[str]
) -> list[dict]:
    try:
        resp = await client.post(
            _THIRD_PARTY_TRANSCRIPT_URL,
            headers={
                "User-Agent": _USER_AGENT_WEB,
                "Accept": "application/json",
                "Accept-Language": "en-US,en;q=0.9",
            },
            json={"url": f"https://www.youtube.com/watch?v={video_id}", "lang": "auto"},
            timeout=12.0,
        )
    except httpx.TimeoutException as exc:
        raise TranscriptError("network", "third-party timeout") from exc
    except httpx.HTTPError as exc:
        raise TranscriptError("network", f"third-party {type(exc).__name__}") from exc
    if resp.status_code in (403, 429):
        raise TranscriptError("blocked", f"third-party HTTP {resp.status_code}")
    if resp.status_code >= 400:
        code = "network" if resp.status_code >= 500 else "unavailable"
        raise TranscriptError(code, f"third-party HTTP {resp.status_code}")
    try:
        payload = resp.json()
    except Exception as exc:
        raise TranscriptError("unavailable", "third-party invalid json") from exc
    segments, code = _parse_third_party_payload(payload)
    if segments:
        return segments
    detail = ""
    if isinstance(payload, dict):
        detail = str(payload.get("error") or payload.get("message") or "")[:120]
    raise TranscriptError(code or "unavailable", f"third-party: {detail}" if detail else "third-party empty")


async def _race_transcript_sources(
    client: httpx.AsyncClient,
    video_id: str,
    langs: list[str],
    invidious_instances: list[str] | None,
    *,
    use_invidious: bool,
    use_third_party: bool,
    use_innertube: bool = True,
    timeout: float = 14.0,
) -> tuple[list[dict], list[str], list[str]]:
    """Race InnerTube/Invidious first; start third-party only if they fail or stall.

    Third-party is delayed by a short grace period so a fast Invidious win does not
    waste its strict per-IP quota.
    """
    tasks: dict[asyncio.Task, str] = {}
    if use_innertube:
        tasks[asyncio.create_task(_fetch_innertube(client, video_id, langs))] = "innertube"
    if use_invidious:
        tasks[asyncio.create_task(
            _fetch_invidious(client, video_id, langs, invidious_instances)
        )] = "invidious"
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    third_party_started = False
    third_party_deadline = loop.time() + _THIRD_PARTY_GRACE_SECONDS
    if use_third_party and not tasks:
        tasks[asyncio.create_task(_fetch_third_party(client, video_id, langs))] = "third_party"
        third_party_started = True
    if not tasks:
        return [], [], []
    codes: list[str] = []
    details: list[str] = []
    pending = set(tasks)
    try:
        # Keep looping while a delayed third-party start is still due even if every
        # primary task has already finished.
        while pending or (use_third_party and not third_party_started):
            now = loop.time()
            if use_third_party and not third_party_started:
                if not pending or now >= third_party_deadline:
                    task = asyncio.create_task(_fetch_third_party(client, video_id, langs))
                    tasks[task] = "third_party"
                    pending.add(task)
                    third_party_started = True
            if not pending:
                break
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            wait_timeout = remaining
            if use_third_party and not third_party_started:
                wait_timeout = min(wait_timeout, max(0.0, third_party_deadline - loop.time()))
            done, pending = await asyncio.wait(
                pending, timeout=wait_timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                continue
            for task in done:
                name = tasks[task]
                try:
                    segments = task.result()
                except TranscriptError as exc:
                    codes.append(exc.code)
                    details.append(f"{name}: {exc.code} {exc.detail}"[:160])
                    continue
                except Exception as exc:
                    codes.append("unavailable")
                    details.append(f"{name}: {type(exc).__name__}")
                    continue
                if segments:
                    return segments, codes, details
                details.append(f"{name}: empty")
        for task in pending:
            codes.append("network")
            details.append(f"{tasks[task]}: timeout")
        return [], codes, details
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def fetch_transcript(
    video_id: str,
    languages: list[str] | None = None,
    *,
    proxy: str | None = None,
    invidious_instances: list[str] | None = None,
    use_invidious: bool = True,
    use_third_party: bool = True,
) -> list[dict]:
    """Fetch transcript segments: youtube-transcript-api → InnerTube → Invidious + third-party fallback."""
    video_id = (video_id or "").strip()
    if not _ID_RE.fullmatch(video_id):
        raise TranscriptError("unavailable", "invalid video id")
    langs = languages or ["fa", "en"]
    proxy_url = proxy or os.environ.get("YOUTUBE_PROXY_URL") or None

    lib_error: Exception | None = None
    try:
        segments = await asyncio.wait_for(
            asyncio.to_thread(_fetch_with_library, video_id, langs, proxy_url),
            timeout=8,
        )
        if segments:
            return segments
    except Exception as exc:
        lib_error = exc
    lib_code = _classify_library_error(lib_error) if lib_error is not None else "no_captions"

    # These are authoritative answers from YouTube's own transcript API; fallbacks cannot help.
    if lib_code in {"video_unavailable", "disabled", "age_restricted"}:
        raise TranscriptError(lib_code, str(lib_error)[:200] if lib_error else "")

    client_kwargs: dict = {
        "timeout": httpx.Timeout(15.0, connect=8.0),
        "follow_redirects": True,
        "headers": {"Accept-Language": "en-US,en;q=0.9"},
    }
    if proxy_url:
        client_kwargs["proxy"] = proxy_url

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            # Run every remaining source concurrently: a blocked InnerTube response or an
            # empty Invidious candidate should never delay the other fallbacks.
            codes = [lib_code]
            details: list[str] = []
            segments, race_codes, race_details = await _race_transcript_sources(
                client,
                video_id,
                langs,
                invidious_instances,
                use_invidious=use_invidious,
                use_third_party=use_third_party,
                use_innertube=True,
            )
            if segments:
                return segments
            codes.extend(race_codes)
            details.extend(race_details)
            code = _pick_error(codes)
            if race_details:
                details.append("; ".join(race_details))
            if lib_error is not None:
                details.append(str(lib_error)[:160])
            detail = " | ".join(part for part in details if part)
            raise TranscriptError(code, detail[:500])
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
    use_third_party: bool = True,
) -> list[BaseTool]:
    async def _fetch(video_id: str, languages: list[str]) -> list[dict]:
        if transcript_fetcher is fetch_transcript:
            return await fetch_transcript(
                video_id,
                languages,
                proxy=proxy,
                invidious_instances=invidious_instances,
                use_third_party=use_third_party,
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
