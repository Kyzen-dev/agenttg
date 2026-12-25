import base64
import json

import httpx
import pytest
import respx

from agenttg.config import load_settings
from agenttg.images.client import ImageClient, ImageError, detect_image_type
from tests.conftest import make_yaml_with


def test_detect_image_type_by_magic_bytes():
    assert detect_image_type(b"\xff\xd8\xff\xe0" + b"jpeg") == ("image.jpg", "image/jpeg")
    assert detect_image_type(b"\x89PNG\r\n\x1a\n" + b"png") == ("image.png", "image/png")
    assert detect_image_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == ("image.webp", "image/webp")
    assert detect_image_type(b"GIF89a...") == ("image.gif", "image/gif")
    assert detect_image_type(b"unknown") == ("image.png", "image/png")


async def test_generate_uses_1xai_endpoint_and_model(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_model = "gpt-image-2.6-flare"
    b64 = base64.b64encode(b"IMG").decode()
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(200, json={"data": [{"b64_json": b64}, {"b64_json": b64}]})
        )
        images = await ImageClient(s).generate("a cat", n=2)
        assert images == [b"IMG", b"IMG"]
        request = route.calls[0].request
        assert request.headers["authorization"] == "Bearer sk-1xai-test"
        payload = json.loads(request.content)
        assert payload["n"] == 2
        assert payload["model"] == "gpt-image-2.6-flare"
        assert payload["quality"] == "low"


async def test_edit_image_uses_openai_edits_multipart(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_model = "gpt-image-2.6-flare"
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/edits").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"b64_json": base64.b64encode(b"EDITED").decode()}]},
            )
        )
        images = await ImageClient(s).edit(b"PNGDATA", "make it cinematic", n=1, size="1024x1024")
        assert images == [b"EDITED"]
        request = route.calls[0].request
        assert request.headers["content-type"].startswith("multipart/form-data")
        body = request.content
        assert b"make it cinematic" in body
        assert b"gpt-image-2.6-flare" in body
        assert b"1024x1024" in body
        assert b'name="quality"' in body
        assert b"\r\n\r\nlow\r\n" in body


async def test_edit_image_sends_jpeg_name_and_mime_for_jpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    jpeg = b"\xff\xd8\xff\xe0" + b"FAKEJPEGDATA"
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/edits").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"b64_json": base64.b64encode(b"EDITED").decode()}]},
            )
        )
        images = await ImageClient(s).edit(jpeg, "make it blue", n=1, size="1024x1024")
        assert images == [b"EDITED"]
        body = route.calls[0].request.content
        assert b'filename="image.jpg"' in body
        assert b"Content-Type: image/jpeg" in body
        assert b"\xff\xd8\xff" in body


async def test_legacy_references_edit_style_still_supported(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPER_API_KEY", "sk-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_edit_style = "references"
    s.models.image_base_url = "https://api.hyperapi.cloud/v1"
    s.models.image_api_key_env = "HYPER_API_KEY"
    with respx.mock:
        route = respx.post("https://api.hyperapi.cloud/v1/images/generations").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"b64_json": base64.b64encode(b"EDITED").decode()}]},
            )
        )
        images = await ImageClient(s).edit(b"PNGDATA", "make it cinematic", n=1, size="1024x1024")
        assert images == [b"EDITED"]
        payload = json.loads(route.calls[0].request.content)
        assert payload["input_references"][0].startswith("data:image/png;base64,")
        assert payload["prompt"] == "make it cinematic"
        assert payload["quality"] == "low"


async def test_missing_image_key_raises_persian_error(tmp_path, monkeypatch):
    monkeypatch.delenv("ONEXAI_API_KEY", raising=False)
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    with pytest.raises(ImageError, match="کلید"):
        await ImageClient(s).generate("a cat")


async def test_generate_surfaces_provider_error_detail(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    with respx.mock:
        respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(400, json={"error": {"message": "prompt rejected by safety system"}})
        )
        with pytest.raises(ImageError) as excinfo:
            await ImageClient(s).generate("a cat")
    text = str(excinfo.value)
    assert "HTTPStatusError" not in text
    assert "prompt rejected by safety system" in text


async def test_generate_retries_transient_5xx_once(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))

    async def no_sleep(_):
        return None

    monkeypatch.setattr("agenttg.images.client.asyncio.sleep", no_sleep)
    b64 = base64.b64encode(b"IMG").decode()
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/generations").mock(
            side_effect=[
                httpx.Response(503, json={"error": {"message": "upstream unavailable"}}),
                httpx.Response(200, json={"data": [{"b64_json": b64}]}),
            ]
        )
        images = await ImageClient(s).generate("a cat")
        assert images == [b"IMG"]
        assert route.call_count == 2


async def test_generate_persistent_5xx_reports_friendly_message(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))

    async def no_sleep(_):
        return None

    monkeypatch.setattr("agenttg.images.client.asyncio.sleep", no_sleep)
    with respx.mock:
        respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(503, json={"error": {"message": "upstream unavailable"}})
        )
        with pytest.raises(ImageError) as excinfo:
            await ImageClient(s).generate("a cat")
    text = str(excinfo.value)
    assert "HTTPStatusError" not in text
    assert "موقتاً" in text or "در دسترس" in text


async def test_generate_timeout_reports_friendly_message(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    with respx.mock:
        respx.post("https://1xai.ir/v1/images/generations").mock(side_effect=httpx.ReadTimeout("timeout"))
        with pytest.raises(ImageError, match="پاسخ نداد"):
            await ImageClient(s).generate("a cat")


async def test_generate_normalizes_nonstandard_portrait_size(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_model = "gpt-image-2.6-flare"
    b64 = base64.b64encode(b"IMG").decode()
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(200, json={"data": [{"b64_json": b64}]})
        )
        await ImageClient(s).generate("a cat", size="1024x1280")
        payload = json.loads(route.calls[0].request.content)
        assert payload["size"] == "1024x1536"
        assert payload["quality"] == "low"


async def test_generate_explicit_quality_and_low_fallback_on_402(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_quality = "high"
    b64 = base64.b64encode(b"IMG").decode()
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/generations").mock(
            side_effect=[
                httpx.Response(
                    402,
                    json={"error": {"message": "Insufficient balance", "code": "insufficient_balance"}},
                ),
                httpx.Response(200, json={"data": [{"b64_json": b64}]}),
            ]
        )
        images = await ImageClient(s).generate("a cat")
    assert images == [b"IMG"]
    assert route.call_count == 2
    qualities = [json.loads(call.request.content)["quality"] for call in route.calls]
    assert qualities == ["high", "low"]


async def test_generate_maps_insufficient_balance_without_english_detail(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    with respx.mock:
        respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(
                402,
                json={"error": {"message": "Insufficient balance", "code": "insufficient_balance"}},
            )
        )
        with pytest.raises(ImageError) as excinfo:
            await ImageClient(s).generate("a cat")
    err = excinfo.value
    assert err.code == "insufficient_balance"
    assert err.status == 402
    assert "اعتبار" in str(err)
    assert "Insufficient balance" not in str(err)


@pytest.mark.parametrize(
    ("status", "code", "needle"),
    [
        (403, "key_capped", "سقف"),
        (429, "rate_limited", "شلوغ"),
        (401, "invalid_api_key", "دسترسی"),
        (500, "upstream_unavailable", "دسترس"),
    ],
)
async def test_generate_maps_known_provider_error_codes(tmp_path, monkeypatch, status, code, needle):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))

    async def no_sleep(_):
        return None

    monkeypatch.setattr("agenttg.images.client.asyncio.sleep", no_sleep)
    with respx.mock:
        respx.post("https://1xai.ir/v1/images/generations").mock(
            return_value=httpx.Response(status, json={"error": {"message": "raw detail", "code": code}})
        )
        with pytest.raises(ImageError) as excinfo:
            await ImageClient(s).generate("a cat")
    assert needle in str(excinfo.value)
    assert "raw detail" not in str(excinfo.value)


async def test_edit_normalizes_size_and_respects_quality(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.image_quality = "medium"
    with respx.mock:
        route = respx.post("https://1xai.ir/v1/images/edits").mock(
            return_value=httpx.Response(
                200, json={"data": [{"b64_json": base64.b64encode(b"EDITED").decode()}]}
            )
        )
        images = await ImageClient(s).edit(b"PNGDATA", "make it blue", size="1024x1280")
    assert images == [b"EDITED"]
    body = route.calls[0].request.content
    assert b"1024x1536" in body
    assert b"\r\n\r\nmedium\r\n" in body
