import base64
import json

import httpx
import respx

from agenttg.config import load_settings
from agenttg.images.client import ImageClient
from tests.conftest import make_yaml_with


async def test_generate_two_images_from_api_payload(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPER_API_KEY", "sk-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.base_url = "https://api.hyperapi.cloud/v1"
    b64 = base64.b64encode(b"IMG").decode()
    with respx.mock:
        route = respx.post("https://api.hyperapi.cloud/v1/images/generations").mock(
            return_value=httpx.Response(200, json={"data": [{"b64_json": b64}, {"b64_json": b64}]})
        )
        images = await ImageClient(s).generate("a cat", n=2)
        assert images == [b"IMG", b"IMG"]
        assert json.loads(route.calls[0].request.content)["n"] == 2


async def test_edit_image_sends_data_url_and_returns_image(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPER_API_KEY", "sk-test")
    monkeypatch.setenv("BOT_TOKEN", "t")
    s = load_settings(make_yaml_with("t", tmp_path))
    s.models.base_url = "https://api.hyperapi.cloud/v1"
    with respx.mock:
        route = respx.post("https://api.hyperapi.cloud/v1/images/generations").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"b64_json": base64.b64encode(b"EDITED").decode()}]},
            )
        )
        images = await ImageClient(s).edit(b"PNGDATA", "make it cinematic", n=1, size="512x512")
        assert images == [b"EDITED"]
        payload = json.loads(route.calls[0].request.content)
        assert payload["model"] == s.models.image_model
        assert payload["input_references"][0].startswith("data:image/png;base64,")
        assert payload["prompt"] == "make it cinematic"
