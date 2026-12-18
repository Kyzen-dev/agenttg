import pytest
from fastapi.testclient import TestClient

from agenttg.webapp.api import create_webapp
from tests.test_telegram_handlers import make_deps
from tests.test_webapp_security import make_init_data


@pytest.fixture
def client(settings):
    deps = make_deps(settings)
    app = create_webapp(deps)
    return TestClient(app), deps


def test_missing_init_data_401(client):
    c, _ = client
    assert c.get("/api/webapp/settings").status_code == 401


def test_settings_get_and_update(client):
    c, deps = client
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/settings", headers=headers)
    assert r.status_code == 200
    assert r.json()["voice_mode"] == "off"
    r = c.post("/api/webapp/settings", json={"voice_mode": "auto"}, headers=headers)
    assert r.status_code == 200
    assert deps.user_state[111]["voice_mode"] == "auto"


def test_memories_list_and_delete(client):
    c, deps = client
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/memories", headers=headers)
    assert r.status_code == 200


async def test_memories_flow(settings):
    deps = make_deps(settings)
    key = await deps.memory.remember(111, "من قهوه دوست دارم")
    c = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/memories", headers=headers)
    assert r.status_code == 200
    items = r.json()
    assert len(items) == 1 and items[0]["text"] == "من قهوه دوست دارم"
    r = c.delete(f"/api/webapp/memories/{key}", headers=headers)
    assert r.status_code == 200
    assert (await deps.memory.list_facts(111)) == []


def test_dashboard_admin_only(client):
    c, _ = client
    headers_user = {"X-Telegram-Init-Data": make_init_data(user_id=222, token="123:ABC")}
    assert c.get("/api/webapp/dashboard", headers=headers_user).status_code == 403
    headers_admin = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/dashboard", headers=headers_admin)
    assert r.status_code == 200
    assert "models" in r.json()


async def test_home_public_and_admin(settings):
    deps = make_deps(settings)
    c = TestClient(create_webapp(deps))
    user_headers = {"X-Telegram-Init-Data": make_init_data(user_id=222, token="123:ABC")}
    r = c.get("/api/webapp/home", headers=user_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["is_admin"] is False
    assert "audit" not in data

    admin_headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/home", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["is_admin"] is True
    assert "audit" in r.json()


async def test_add_memory_validation_and_success(settings):
    deps = make_deps(settings)
    c = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    assert c.post("/api/webapp/memories", json={"text": "  "}, headers=headers).status_code == 400
    r = c.post(
        "/api/webapp/memories",
        json={"text": "من پروژهٔ AgentTg را می‌سازم", "category": "پروژه"},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["category"] == "پروژه"
    facts = await deps.memory.list_facts(111)
    assert facts[0].text == "من پروژهٔ AgentTg را می‌سازم"


async def test_tts_endpoint_returns_audio(settings, monkeypatch):
    deps = make_deps(settings)

    class FakeCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            return b"RIFF-fake"

    monkeypatch.setattr("agenttg.webapp.api.CillaVoiceClient", FakeCilla)
    c = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.post("/api/webapp/tts", json={"text": "سلام دنیا", "model": "mini", "voice": "parisa.wav"}, headers=headers)
    assert r.status_code == 200
    assert r.content == b"RIFF-fake"
    assert r.headers["content-type"].startswith("audio/wav")


def test_tts_rejects_non_persian_text(client):
    c, _ = client
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.post("/api/webapp/tts", json={"text": "hello world only english"}, headers=headers)
    assert r.status_code == 400
    assert "فارسی" in r.json()["detail"]


def test_voice_history_endpoint(client, tmp_path):
    import asyncio

    from agenttg.voice.assets import VoiceAssetStore
    from tests.test_voice_assets import _wav

    c, deps = client
    store = VoiceAssetStore(tmp_path / "voice_assets.db", tmp_path / "voice-assets")
    asyncio.run(store.setup())
    asset = asyncio.run(store.add(111, _wav(), "سلام", "mini", "parisa.wav"))
    deps.voice_assets = store

    headers = {"X-Telegram-Init-Data": make_init_data(user_id=111, token="123:ABC")}
    r = c.get("/api/webapp/voice-history", headers=headers)
    assert r.status_code == 200
    item = r.json()[0]
    assert item["id"] == asset["id"]
    assert item["url"].startswith("/api/webapp/voice/")

    audio = c.get(item["url"])
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")

    other = c.get("/api/webapp/voice-history", headers={"X-Telegram-Init-Data": make_init_data(user_id=222, token="123:ABC")})
    assert other.json() == []
