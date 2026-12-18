"""Per-user voice assets + signed media URLs."""
import io
import wave

from agenttg.voice.assets import VoiceAssetStore
from agenttg.webapp.security import media_token, verify_media_token


def _wav(seconds=0.1, rate=8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


async def test_assets_are_scoped_and_pruned(tmp_path):
    store = VoiceAssetStore(tmp_path / "assets.db", tmp_path / "files")
    await store.setup()
    data = _wav()
    first = await store.add(1, data, "سلام", "mini", "parisa.wav")
    second = await store.add(2, data, "دوم", "lite", "voice1.wav")

    assert [a["id"] for a in await store.list(1)] == [first["id"]]
    assert [a["id"] for a in await store.list(2)] == [second["id"]]
    assert await store.get(1, second["id"]) is None
    assert (tmp_path / "files" / first["filename"]).exists()

    for i in range(25):
        await store.add(1, data, f"متن {i}", "mini", "parisa.wav")
    rows = await store.list(1, limit=100)
    assert len(rows) == 20

    assert await store.delete(1, rows[0]["id"]) is True
    assert await store.get(1, rows[0]["id"]) is None


async def test_media_tokens_are_short_lived_and_tamper_proof():
    token = "123:ABC"
    expires, signature = media_token(token, 7, "asset", ttl_s=600)
    assert verify_media_token(token, 7, "asset", expires, signature) is True
    assert verify_media_token(token, 8, "asset", expires, signature) is False
    assert verify_media_token(token, 7, "other", expires, signature) is False
    assert verify_media_token(token, 7, "asset", expires, signature + "0") is False
