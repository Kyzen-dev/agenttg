"""YouTube transcript fetching: parsers, InnerTube/Invidious fallback and Persian errors."""
from __future__ import annotations

import httpx
import pytest
import respx

from agenttg.telegram import youtube_handlers as yt_handlers
from agenttg.tools import youtube as yt
from agenttg.tools.youtube import (
    TranscriptError,
    fetch_transcript,
    parse_timedtext,
    transcript_error_message,
    youtube_tools,
)
from tests.test_telegram_handlers import make_deps
from tests.test_youtube_ux import FakeBot, FakeModel

VIDEO = "dQw4w9WgXcQ"
PLAYER_RE = r"https://www\.youtube\.com/youtubei/v1/player\?.*"


def test_parse_timedtext_xml_format3():
    raw = (
        '<timedtext format="3"><body>'
        '<p t="1360" d="1680">سلام &amp; دنیا</p>'
        '<p t="3040" d="2000">Second line</p>'
        "</body></timedtext>"
    )
    segs = parse_timedtext(raw)
    assert len(segs) == 2
    assert segs[0]["text"] == "سلام & دنیا"
    assert segs[0]["start"] == pytest.approx(1.36)
    assert segs[0]["duration"] == pytest.approx(1.68)
    assert segs[1]["text"] == "Second line"


def test_parse_timedtext_xml_transcript_and_json3():
    xml = '<transcript><text start="0.5" dur="2.5">hello &lt;b&gt;</text></transcript>'
    assert parse_timedtext(xml) == [{"text": "hello <b>", "start": 0.5, "duration": 2.5}]

    raw = (
        '{"events": ['
        '{"tStartMs": 1000, "dDurationMs": 2000, "segs": [{"utf8": "Hi "}, {"utf8": "there"}]},'
        '{"tStartMs": 5000, "dDurationMs": 1000}'
        "]}"
    )
    assert parse_timedtext(raw) == [{"text": "Hi there", "start": 1.0, "duration": 2.0}]


def test_parse_timedtext_vtt_and_empty():
    raw = (
        "WEBVTT\nKind: captions\nLanguage: en\n\n"
        "00:00:10.349 --> 00:00:11.349 align:start position:0%\n"
        "<v Speaker>Hello</v>\n\n"
        "00:01:00.000 --> 00:01:02.500\n"
        "World &amp; friends\n"
    )
    segs = parse_timedtext(raw)
    assert len(segs) == 2
    assert segs[0]["text"] == "Hello"
    assert segs[0]["start"] == pytest.approx(10.349)
    assert segs[1] == {"text": "World & friends", "start": 60.0, "duration": 2.5}
    assert parse_timedtext("") == []
    assert parse_timedtext("not a transcript") == []


async def test_fetch_transcript_falls_back_to_innertube_and_timedtext(monkeypatch):
    from youtube_transcript_api import PoTokenRequired

    seen = {}

    def library(video_id, langs, proxy=None):
        seen["proxy"] = proxy
        raise PoTokenRequired(video_id)

    monkeypatch.setattr(yt, "_fetch_with_library", library)

    player = {
        "playabilityStatus": {"status": "OK"},
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {
                        "languageCode": "en",
                        "kind": "asr",
                        "baseUrl": f"https://www.youtube.com/api/timedtext?v={VIDEO}&lang=en&fmt=srv3",
                    }
                ]
            }
        },
    }
    xml = '<timedtext format="3"><body><p t="1360" d="1680">First</p></body></timedtext>'
    with respx.mock:
        player_route = respx.post(url__regex=PLAYER_RE).mock(
            return_value=httpx.Response(200, json=player)
        )
        timed_route = respx.get(
            f"https://www.youtube.com/api/timedtext?v={VIDEO}&lang=en&fmt=srv3"
        ).mock(return_value=httpx.Response(200, text=xml))
        segments = await fetch_transcript(VIDEO, ["fa", "en"], proxy="http://proxy.local:8080", use_invidious=False)

    assert segments == [{"text": "First", "start": pytest.approx(1.36), "duration": pytest.approx(1.68)}]
    assert player_route.call_count == 1
    assert timed_route.call_count == 1
    assert seen["proxy"] == "http://proxy.local:8080"
    body = player_route.calls[0].request.content.decode()
    assert VIDEO in body and "ANDROID" in body


async def test_fetch_transcript_falls_back_to_invidious_when_youtube_blocked(monkeypatch):
    from youtube_transcript_api import RequestBlocked

    def library(video_id, langs, proxy=None):
        raise RequestBlocked(video_id)

    monkeypatch.setattr(yt, "_fetch_with_library", library)
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    vtt = (
        "WEBVTT\n\n00:00:10.349 --> 00:00:11.349\n"
        "JEFF POSNICK: Hello from Invidious\n"
    )
    with respx.mock:
        player_route = respx.post(url__regex=PLAYER_RE).mock(
            return_value=httpx.Response(200, json=blocked)
        )
        seen_vtt = []

        def captions_responder(request):
            if "label" in request.url.params:
                seen_vtt.append(request.url.params["label"])
                return httpx.Response(200, text=vtt)
            return httpx.Response(
                200,
                json={
                    "captions": [
                        {
                            "label": "English",
                            "languageCode": "en",
                            "url": f"/api/v1/captions/{VIDEO}?label=English",
                        }
                    ]
                },
            )

        captions = respx.get(f"https://yt.chocolatemoo53.com/api/v1/captions/{VIDEO}").mock(
            side_effect=captions_responder
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"])

    assert segments == [
        {"text": "JEFF POSNICK: Hello from Invidious", "start": pytest.approx(10.349), "duration": pytest.approx(1.0)}
    ]
    assert player_route.call_count >= 1
    assert captions.call_count == 2
    assert seen_vtt == ["English"]


async def test_fetch_transcript_uses_configured_invidious_without_public_list(monkeypatch):
    from youtube_transcript_api import PoTokenRequired

    def library(video_id, langs, proxy=None):
        raise PoTokenRequired(video_id)

    monkeypatch.setattr(yt, "_fetch_with_library", library)
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))

        def captions_responder(request):
            if "label" in request.url.params:
                return httpx.Response(
                    200,
                    text='<transcript><text start="0" dur="1">سلام</text></transcript>',
                )
            return httpx.Response(
                200,
                json={"captions": [{"label": "Persian", "languageCode": "fa"}]},
            )

        respx.get("https://inv.example/api/v1/captions/" + VIDEO).mock(
            side_effect=captions_responder
        )
        segments = await fetch_transcript(
            VIDEO, ["fa", "en"], invidious_instances=["https://inv.example/"]
        )
    assert segments == [{"text": "سلام", "start": 0.0, "duration": 1.0}]


@pytest.mark.parametrize(
    ("library_exc", "player", "expected_code", "message_part"),
    [
        ("TranscriptsDisabled", {"playabilityStatus": {"status": "OK"}}, "disabled", "غیرفعال"),
        (
            "NoTranscriptFound",
            {"playabilityStatus": {"status": "OK"}},
            "no_captions",
            "زیرنویس ندارد",
        ),
        (
            "VideoUnavailable",
            {"playabilityStatus": {"status": "ERROR", "reason": "Video unavailable"}},
            "video_unavailable",
            "در دسترس نیست",
        ),
        (
            "RequestBlocked",
            {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}},
            "blocked",
            "محدود",
        ),
        (
            "AgeRestricted",
            {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm your age"}},
            "age_restricted",
            "سنی",
        ),
    ],
)
async def test_fetch_transcript_error_classification(
    monkeypatch, library_exc, player, expected_code, message_part
):
    from youtube_transcript_api import (
        AgeRestricted,
        NoTranscriptFound,
        RequestBlocked,
        TranscriptsDisabled,
        VideoUnavailable,
    )

    errors = {
        "TranscriptsDisabled": lambda: TranscriptsDisabled(VIDEO),
        "NoTranscriptFound": lambda: NoTranscriptFound(VIDEO, ["fa", "en"], None),
        "VideoUnavailable": lambda: VideoUnavailable(VIDEO),
        "RequestBlocked": lambda: RequestBlocked(VIDEO),
        "AgeRestricted": lambda: AgeRestricted(VIDEO),
    }

    def library(video_id, langs, proxy=None):
        raise errors[library_exc]()

    monkeypatch.setattr(yt, "_fetch_with_library", library)
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=player))
        with pytest.raises(TranscriptError) as excinfo:
            await fetch_transcript(VIDEO, ["fa", "en"], use_invidious=False)
    assert excinfo.value.code == expected_code
    message = transcript_error_message(excinfo.value)
    assert message_part in message


async def test_fetch_transcript_invalid_id_raises_friendly_error():
    with pytest.raises(TranscriptError) as excinfo:
        await fetch_transcript("not-an-id", use_invidious=False)
    assert excinfo.value.code == "unavailable"
    assert "زیرنویس" in transcript_error_message(excinfo.value)


async def test_handler_shows_specific_persian_error(settings):
    deps = make_deps(settings)
    bot = FakeBot()

    async def disabled_fetcher(video_id, languages):
        raise TranscriptError("disabled")

    ok = await yt_handlers.handle_youtube_summarize(
        deps, bot, 10, 222, VIDEO, "standard", model=FakeModel(), fetcher=disabled_fetcher
    )
    assert ok is False
    last = bot.edits[-1]
    assert "غیرفعال" in last["text"]
    callbacks = [
        b.callback_data for row in last["markup"].inline_keyboard for b in row if b.callback_data
    ]
    assert f"yt:go:{VIDEO}" in callbacks


async def test_agent_tool_maps_transcript_error_to_friendly_message():
    async def blocked_fetch(video_id, languages):
        raise TranscriptError("blocked")

    tool = youtube_tools(transcript_fetcher=blocked_fetch)[0]
    result = await tool.ainvoke({"url": f"https://youtu.be/{VIDEO}"})
    assert "محدود" in result
    assert "blocked" not in result


async def test_innertube_no_captions_still_falls_back_to_invidious(monkeypatch):
    """A no-caption result from InnerTube must not stop later fallbacks."""
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    player_no_captions = {"playabilityStatus": {"status": "OK"}}
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nسلام از اینویدیوس\n"
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=player_no_captions))

        def captions_responder(request):
            if "label" in request.url.params:
                return httpx.Response(200, text=vtt)
            return httpx.Response(
                200,
                json={"captions": [{"label": "Persian", "languageCode": "fa"}]},
            )

        respx.get(f"https://inv.example/api/v1/captions/{VIDEO}").mock(side_effect=captions_responder)
        segments = await fetch_transcript(
            VIDEO,
            ["fa", "en"],
            invidious_instances=["https://inv.example"],
            use_third_party=False,
        )
    assert segments == [{"text": "سلام از اینویدیوس", "start": 1.0, "duration": 1.0}]


async def test_innertube_error_on_one_client_does_not_abort_remaining_clients():
    """If ANDROID returns ERROR/UNPLAYABLE, IOS/ANDROID_VR must still be tried."""
    clients_seen = []

    def player_responder(request):
        client = request.headers.get("X-YouTube-Client-Name", "")
        clients_seen.append(client)
        if client == "3":  # ANDROID
            return httpx.Response(
                200,
                json={"playabilityStatus": {"status": "ERROR", "reason": "Video unavailable"}},
            )
        return httpx.Response(
            200,
            json={
                "playabilityStatus": {"status": "OK"},
                "captions": {
                    "playerCaptionsTracklistRenderer": {
                        "captionTracks": [
                            {
                                "languageCode": "en",
                                "baseUrl": f"https://www.youtube.com/api/timedtext?v={VIDEO}&lang=en&fmt=srv3",
                            }
                        ]
                    }
                },
            },
        )

    xml = '<timedtext format="3"><body><p t="1000" d="2000">Recovered</p></body></timedtext>'
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(side_effect=player_responder)
        respx.get(f"https://www.youtube.com/api/timedtext?v={VIDEO}&lang=en&fmt=srv3").mock(
            return_value=httpx.Response(200, text=xml)
        )
        segments = await yt._fetch_innertube(httpx.AsyncClient(), VIDEO, ["fa", "en"])
    assert segments == [{"text": "Recovered", "start": 1.0, "duration": 2.0}]
    assert clients_seen[:2] == ["3", "5"]


async def test_fetch_transcript_falls_back_to_third_party(monkeypatch):
    from youtube_transcript_api import RequestBlocked

    def library(video_id, langs, proxy=None):
        raise RequestBlocked(video_id)

    monkeypatch.setattr(yt, "_fetch_with_library", library)
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))
        tx_route = respx.post("https://transcribeyoutube.com/api/transcript").mock(
            return_value=httpx.Response(
                200,
                json={
                    "ok": True,
                    "videoId": VIDEO,
                    "transcript": [
                        {"text": "Hello &amp; welcome", "start": 1.5, "dur": 2.5},
                        {"text": "Second line", "start": 5.0, "dur": 1.0},
                    ],
                },
            )
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"], use_invidious=False)
    assert segments == [
        {"text": "Hello & welcome", "start": 1.5, "duration": 2.5},
        {"text": "Second line", "start": 5.0, "duration": 1.0},
    ]
    assert tx_route.call_count == 1
    sent = tx_route.calls[0].request.content.decode()
    assert VIDEO in sent and "auto" in sent


@pytest.mark.parametrize(
    ("payload", "expected_code", "message_part"),
    [
        ({"ok": False, "error": "NO_CAPTIONS"}, "no_captions", "زیرنویس ندارد"),
        ({"ok": False, "error": "AUTOMATED_ACCESS"}, "blocked", "محدود"),
    ],
)
async def test_third_party_error_codes_map_to_friendly_errors(
    monkeypatch, payload, expected_code, message_part
):
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))
        respx.post("https://transcribeyoutube.com/api/transcript").mock(
            return_value=httpx.Response(200, json=payload)
        )
        with pytest.raises(TranscriptError) as excinfo:
            await fetch_transcript(VIDEO, ["fa", "en"], use_invidious=False)
    assert excinfo.value.code == expected_code
    assert message_part in transcript_error_message(excinfo.value)


async def test_default_invidious_instance_is_tried_without_public_list(monkeypatch):
    """Public instance lists are slow and volatile; the known default must be tried first."""
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    vtt = "WEBVTT\n\n00:00:02.000 --> 00:00:03.000\nDefault worked\n"
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))
        respx.get(f"https://yt.chocolatemoo53.com/api/v1/captions/{VIDEO}").mock(
            side_effect=lambda request: httpx.Response(
                200,
                text=vtt,
                json=None,
            ) if "label" in request.url.params else httpx.Response(
                200,
                json={"captions": [{"label": "English", "languageCode": "en"}]},
            )
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"], use_third_party=False)
    assert segments == [{"text": "Default worked", "start": 2.0, "duration": 1.0}]


async def test_invidious_uses_public_list_when_default_has_no_captions(monkeypatch):
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    vtt = "WEBVTT\n\n00:00:04.000 --> 00:00:05.000\nFrom public list\n"
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))
        respx.get(f"https://yt.chocolatemoo53.com/api/v1/captions/{VIDEO}").mock(
            return_value=httpx.Response(200, json={"captions": []})
        )
        list_route = respx.get("https://api.invidious.io/instances.json?sort_by=type,health").mock(
            return_value=httpx.Response(
                200, json=[["inv2.example", {"type": "https", "api": True}]]
            )
        )

        def captions_responder(request):
            if "label" in request.url.params:
                return httpx.Response(200, text=vtt)
            return httpx.Response(
                200,
                json={"captions": [{"label": "English", "languageCode": "en"}]},
            )

        respx.get(f"https://inv2.example/api/v1/captions/{VIDEO}").mock(
            side_effect=captions_responder
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"], use_third_party=False)
    assert segments == [{"text": "From public list", "start": 4.0, "duration": 1.0}]
    assert list_route.call_count == 1


async def test_third_party_is_skipped_when_invidious_succeeds(monkeypatch):
    """A fast Invidious transcript must not spend the limited third-party quota."""
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nInvidious won\n"
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))

        def captions_responder(request):
            if "label" in request.url.params:
                return httpx.Response(200, text=vtt)
            return httpx.Response(
                200,
                json={"captions": [{"label": "English", "languageCode": "en"}]},
            )

        respx.get(f"https://yt.chocolatemoo53.com/api/v1/captions/{VIDEO}").mock(
            side_effect=captions_responder
        )
        tx_route = respx.post("https://transcribeyoutube.com/api/transcript").mock(
            return_value=httpx.Response(200, json={"ok": True, "transcript": [{"text": "unused"}]})
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"])
    assert segments == [{"text": "Invidious won", "start": 1.0, "duration": 1.0}]
    assert tx_route.call_count == 0


async def test_third_party_starts_when_invidious_has_no_captions(monkeypatch):
    from youtube_transcript_api import RequestBlocked

    monkeypatch.setattr(yt, "_fetch_with_library", lambda *a, **k: (_ for _ in ()).throw(RequestBlocked(VIDEO)))
    blocked = {"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "Sign in to confirm you're not a bot"}}
    with respx.mock:
        respx.post(url__regex=PLAYER_RE).mock(return_value=httpx.Response(200, json=blocked))
        respx.get(f"https://yt.chocolatemoo53.com/api/v1/captions/{VIDEO}").mock(
            return_value=httpx.Response(200, json={"captions": []})
        )
        respx.get("https://api.invidious.io/instances.json?sort_by=type,health").mock(
            return_value=httpx.Response(200, json=[])
        )
        tx_route = respx.post("https://transcribeyoutube.com/api/transcript").mock(
            return_value=httpx.Response(
                200,
                json={"ok": True, "transcript": [{"text": "Third party fallback", "start": 2.0, "dur": 1.5}]},
            )
        )
        segments = await fetch_transcript(VIDEO, ["fa", "en"])
    assert segments == [{"text": "Third party fallback", "start": 2.0, "duration": 1.5}]
    assert tx_route.call_count == 1


def test_third_party_payload_is_capped_to_protect_context():
    payload = {
        "ok": True,
        "transcript": [{"text": "الف" * 1000, "start": i, "dur": 1} for i in range(500)],
    }
    segments, code = yt._parse_third_party_payload(payload)
    assert code == ""
    assert segments
    assert len(segments) <= yt._MAX_THIRD_PARTY_SEGMENTS
    assert sum(len(s["text"]) for s in segments) <= yt._MAX_THIRD_PARTY_CHARS + 1000


def test_caption_selection_prefers_requested_language_then_manual():
    tracks = [
        {"languageCode": "en", "kind": "", "baseUrl": "https://example/en-manual"},
        {"languageCode": "fa", "kind": "asr", "baseUrl": "https://example/fa-auto"},
        {"languageCode": "fa", "kind": "", "baseUrl": "https://example/fa-manual"},
    ]
    assert yt._select_caption_track(tracks, ["fa", "en"])["baseUrl"] == "https://example/fa-manual"

    captions = [
        {"languageCode": "en", "label": "English", "url": "/en"},
        {"languageCode": "fa", "label": "Persian (auto-generated)", "url": "/fa-auto"},
        {"languageCode": "fa", "label": "Persian", "url": "/fa-manual"},
    ]
    assert yt._select_invidious_caption(captions, ["fa", "en"])["label"] == "Persian"
