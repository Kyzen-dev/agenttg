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
        instances = respx.get("https://api.invidious.io/instances.json?sort_by=type,health").mock(
            return_value=httpx.Response(
                200, json=[["yt.chocolatemoo53.com", {"type": "https", "api": True}]]
            )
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
    assert player_route.call_count == 3  # ANDROID, IOS, ANDROID_VR
    assert instances.call_count == 1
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
