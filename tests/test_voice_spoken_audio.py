from agenttg.voice.audio import wav_to_ogg
from agenttg.voice.spoken import prepare_spoken_text


def test_spoken_strips_markdown_latin_emoji():
    raw = "**عنوان مهم**\nاین یک `code` است و [لینک](https://x.com) و 😀 و GPT-4o و کلمهٔ فارسی."
    out = prepare_spoken_text(raw)
    assert "**" not in out and "`" not in out
    assert "GPT" not in out
    assert "😀" not in out
    assert "https" not in out
    assert "کلمهٔ فارسی" in out


def test_spoken_caps_at_sentence_boundary():
    text = " ".join(f"جملهٔ شمارهٔ {i} با چند کلمهٔ اضافه." for i in range(60))
    out = prepare_spoken_text(text, max_chars=300)
    assert len(out) <= 320
    assert out.rstrip().endswith(".")


async def test_wav_to_ogg_with_fake_runner(tmp_path):
    async def runner(args, input_bytes):
        assert "libopus" in args
        return b"OggS-opus-bytes"

    out = await wav_to_ogg(b"RIFF-wav", runner=runner)
    assert out == b"OggS-opus-bytes"


async def test_wav_to_ogg_returns_none_without_ffmpeg():
    out = await wav_to_ogg(b"RIFF-wav", runner=None, ffmpeg="definitely-missing-ffmpeg-xyz")
    assert out is None
