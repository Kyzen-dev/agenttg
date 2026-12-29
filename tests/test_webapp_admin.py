"""Admin control dashboard API: status, logs, restart request, credits."""
import asyncio
import time

from fastapi.testclient import TestClient

from agenttg.economy import CreditStore
from agenttg.webapp.api import create_webapp
from tests.test_telegram_handlers import make_deps
from tests.test_webapp_security import make_init_data


def _headers(uid=111):
    return {"X-Telegram-Init-Data": make_init_data(user_id=uid, token="123:ABC")}


def _client(settings, tmp_path, monkeypatch):
    import agenttg.webapp.api as api_module

    deps = make_deps(settings)
    deps.settings.db.sqlite_path = tmp_path / "core.db"
    credits = CreditStore(tmp_path / "credits.db")
    asyncio.run(credits.setup())
    deps.credits = credits
    monkeypatch.setattr(api_module, "ROOT", tmp_path)
    return TestClient(create_webapp(deps)), deps, tmp_path


def test_admin_status_is_admin_only(settings, tmp_path, monkeypatch):
    c, deps, _ = _client(settings, tmp_path, monkeypatch)
    r = c.get("/api/webapp/admin/status", headers=_headers(111))
    assert r.status_code == 200
    data = r.json()
    assert {"models", "voice_service", "audit", "users", "uptime_s"} <= set(data)
    assert c.get("/api/webapp/admin/status", headers=_headers(222)).status_code == 403


def test_admin_logs_returns_tail(settings, tmp_path, monkeypatch):
    c, deps, root = _client(settings, tmp_path, monkeypatch)
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "agenttg.log").write_text("\n".join(f"line {i}" for i in range(200)), encoding="utf-8")
    r = c.get("/api/webapp/admin/logs?source=agenttg&lines=20", headers=_headers())
    assert r.status_code == 200
    assert r.json()["lines"][-1] == "line 199"
    assert len(r.json()["lines"]) == 20


def test_admin_logs_invalid_lines_falls_back(settings, tmp_path, monkeypatch):
    c, deps, root = _client(settings, tmp_path, monkeypatch)
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "agenttg.log").write_text("\n".join(f"line {i}" for i in range(100)), encoding="utf-8")
    r = c.get("/api/webapp/admin/logs?lines=abc", headers=_headers())
    assert r.status_code == 200
    assert len(r.json()["lines"]) == 80


def test_admin_restart_writes_control_request(settings, tmp_path, monkeypatch):
    c, deps, root = _client(settings, tmp_path, monkeypatch)
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    assert c.post("/api/webapp/admin/restart", json={"target": "bot"}, headers=_headers()).status_code == 503
    (logs / "watchdog.heartbeat").write_text(str(time.time()), encoding="ascii")
    r = c.post("/api/webapp/admin/restart", json={"target": "cilla"}, headers=_headers())
    assert r.status_code == 200
    assert (logs / "control.request").read_text(encoding="ascii") == "cilla"
    assert c.post("/api/webapp/admin/restart", json={"target": "x"}, headers=_headers()).status_code == 400


def test_admin_credits_add_and_list(settings, tmp_path, monkeypatch):
    c, deps, _ = _client(settings, tmp_path, monkeypatch)
    r = c.post("/api/webapp/admin/credits", json={"user_id": 222, "amount": 5, "reason": "gift"}, headers=_headers())
    assert r.status_code == 200
    assert r.json()["credits"] == 5
    rows = c.get("/api/webapp/admin/credits", headers=_headers()).json()
    assert any(row["user_id"] == 222 and row["credits"] == 5 for row in rows)
    assert c.post("/api/webapp/admin/credits", json={"user_id": 222, "amount": 0}, headers=_headers()).status_code == 400
    assert c.post("/api/webapp/admin/credits", json={"user_id": 0, "amount": 5}, headers=_headers()).status_code == 400
    assert c.post("/api/webapp/admin/credits", json={"user_id": -5, "amount": 5}, headers=_headers()).status_code == 400
    assert c.get("/api/webapp/admin/credits", headers=_headers(222)).status_code == 403
