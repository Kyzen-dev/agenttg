import httpx
import pytest

from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError

BASE = "http://127.0.0.1:8000"


async def test_transcribe_success(respx_mock, tmp_path):
    respx_mock.post(f"{BASE}/api/stt").mock(
        return_value=httpx.Response(200, json={"text": "سلام دستیار", "process_time": 2.1})
    )
    client = CillaVoiceClient(BASE)
    f = tmp_path / "voice.ogg"
    f.write_bytes(b"OggS fake")
    assert await client.transcribe(f) == "سلام دستیار"


async def test_transcribe_unavailable(respx_mock, tmp_path):
    respx_mock.post(f"{BASE}/api/stt").mock(return_value=httpx.Response(503))
    client = CillaVoiceClient(BASE)
    f = tmp_path / "voice.ogg"
    f.write_bytes(b"OggS fake")
    with pytest.raises(VoiceUnavailableError):
        await client.transcribe(f)


async def test_synthesize_returns_wav_bytes(respx_mock):
    respx_mock.post(f"{BASE}/api/tts/stream").mock(
        return_value=httpx.Response(200, content=b"RIFFxxxxWAVE")
    )
    client = CillaVoiceClient(BASE)
    wav = await client.synthesize("سلام", model="lite", voice="parisa.wav")
    assert wav.startswith(b"RIFF")


async def test_synthesize_network_error(respx_mock):
    respx_mock.post(f"{BASE}/api/tts/stream").mock(side_effect=httpx.ConnectError("down"))
    client = CillaVoiceClient(BASE)
    with pytest.raises(VoiceUnavailableError):
        await client.synthesize("سلام")


async def test_status(respx_mock):
    respx_mock.get(f"{BASE}/api/status").mock(
        return_value=httpx.Response(200, json={"stt_available": True, "quantize": False})
    )
    client = CillaVoiceClient(BASE)
    assert (await client.status())["stt_available"] is True


async def test_history(respx_mock):
    respx_mock.get(f"{BASE}/api/history").mock(
        return_value=httpx.Response(
            200,
            json=[{"filename": "speech_test.wav", "duration": 3.3, "size_kb": 154.7, "created": "2026-11-26T09:58:16"}],
        )
    )
    client = CillaVoiceClient(BASE)
    rows = await client.history(5)
    assert rows[0]["filename"] == "speech_test.wav"
    assert rows[0]["duration"] == 3.3
