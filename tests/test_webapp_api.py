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
