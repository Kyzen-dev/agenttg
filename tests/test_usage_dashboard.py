"""Usage tracking, dashboard aggregates, and Mini App settings (language/persona/model)."""
import asyncio
import sqlite3
import time

from fastapi.testclient import TestClient

from agenttg.usage import UsageCallback, UsageStore, estimate_cost
from agenttg.user_settings import UserSettingsStore
from agenttg.webapp.api import create_webapp
from tests.test_telegram_handlers import make_deps
from tests.test_webapp_security import make_init_data


def _headers(uid=111):
    return {"X-Telegram-Init-Data": make_init_data(user_id=uid, token="123:ABC")}


async def test_user_settings_roundtrip_new_fields(tmp_path):
    store = UserSettingsStore(tmp_path / "settings.db")
    await store.setup()
    await store.set(1, language="en", persona_name="استاد", persona_tone="رسمی")
    values = await store.get(1)
    assert values["language"] == "en"
    assert values["persona_name"] == "استاد"
    assert values["persona_tone"] == "رسمی"


def test_estimate_cost_rules():
    assert estimate_cost("opencode/deepseek-free", 1000, 1000) == 0.0
    assert estimate_cost("openai:gpt-4o-mini", 1_000_000, 1_000_000) == 0.75
    assert estimate_cost("openai:gpt-4o-mini", 1_000_000, 0, {"gpt-4o-mini": [0.5, 2.0]}) == 0.5
    assert estimate_cost("unknown", 100, 100, {}) == 0.0


async def test_usage_store_summary_excludes_old_and_aggregates(tmp_path):
    store = UsageStore(tmp_path / "usage.db")
    await store.setup()
    await store.record(222, "openai:gpt-4o-mini", 100, 50, 0.01)
    await store.record(222, "openai:gpt-4o-mini", 200, 100, 0.02)
    await store.record(222, "gemini:flash", 10, 5, 0.0)
    old = time.time() - 10 * 86400
    await store.record(222, "openai:gpt-4o-mini", 999, 999, 9.99, ts=old)

    summary = await store.summary(7)
    assert summary["total_input"] == 310
    assert summary["total_output"] == 155
    assert summary["total_tokens"] == 465
    assert summary["total_cost"] == 0.03
    models = {row["model"]: row for row in summary["by_model"]}
    assert models["openai:gpt-4o-mini"]["input_tokens"] == 300
    assert models["gemini:flash"]["output_tokens"] == 5
    assert sum(day["tokens"] for day in summary["daily"]) == 465


async def test_usage_callback_records_llm_tokens(tmp_path):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    store = UsageStore(tmp_path / "usage.db")
    await store.setup()
    callback = UsageCallback(store, user_id=222, pricing={"gpt-4o-mini": [0.5, 2.0]})
    message = AIMessage(
        content="سلام",
        usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        response_metadata={"model_name": "gpt-4o-mini"},
    )
    result = LLMResult(generations=[[ChatGeneration(message=message)]], llm_output={"model_name": "gpt-4o-mini"})
    callback.on_llm_end(result)
    summary = {"total_input": 0, "total_output": 0, "total_cost": 0}
    for _ in range(30):
        await asyncio.sleep(0.1)
        summary = await store.summary(7)
        if summary["total_input"]:
            break
    assert summary["total_input"] == 100
    assert summary["total_output"] == 50
    assert summary["total_cost"] > 0


def _client_with_stores(settings, tmp_path, monkeypatch=None):
    deps = make_deps(settings)
    settings.db.sqlite_path = tmp_path / "core.db"
    store = UserSettingsStore(tmp_path / "user_settings.db")
    asyncio.run(store.setup())
    deps.settings_store = store
    usage = UsageStore(tmp_path / "usage.db")
    asyncio.run(usage.setup())
    deps.usage_store = usage
    return TestClient(create_webapp(deps)), deps, usage


def test_webapp_settings_language_persona_roundtrip(settings, tmp_path):
    c, deps, _ = _client_with_stores(settings, tmp_path)
    r = c.post(
        "/api/webapp/settings",
        json={"language": "en", "persona_name": "استاد", "persona_tone": "رسمی"},
        headers=_headers(222),
    )
    assert r.status_code == 200
    data = c.get("/api/webapp/settings", headers=_headers(222)).json()
    assert data["language"] == "en"
    assert data["persona"]["name"] == "استاد"
    assert data["persona"]["tone"] == "رسمی"

    assert c.post("/api/webapp/settings", json={"language": "xx"}, headers=_headers(222)).status_code == 400
    assert c.post("/api/webapp/settings", json={"persona_name": " "}, headers=_headers(222)).status_code == 400


def test_webapp_settings_main_model_owner_only(settings, tmp_path, monkeypatch):
    import agenttg.webapp.api as api_module

    c, deps, _ = _client_with_stores(settings, tmp_path)
    calls = []

    async def fake_model_set(deps_arg, model_spec, user_id):
        calls.append((model_spec, user_id))
        if "bad" in model_spec:
            return "❌ مدل نامعتبر است."
        deps_arg.settings.models.main = model_spec
        return f"✅ مدل به «{model_spec}» تغییر کرد."

    monkeypatch.setattr(api_module, "on_model_set", fake_model_set)
    assert c.post("/api/webapp/settings", json={"main_model": "openai:gpt-4o-mini"}, headers=_headers(222)).status_code == 403
    r = c.post("/api/webapp/settings", json={"main_model": "openai:gpt-4o-mini"}, headers=_headers(111))
    assert r.status_code == 200
    assert calls == [("openai:gpt-4o-mini", 111)]
    assert c.post("/api/webapp/settings", json={"main_model": "bad"}, headers=_headers(111)).status_code == 400


def test_dashboard_includes_usage_and_conversations(settings, tmp_path):
    c, deps, usage = _client_with_stores(settings, tmp_path)
    conn = sqlite3.connect(tmp_path / "core.db")
    conn.execute("CREATE TABLE checkpoints (thread_id TEXT)")
    conn.executemany("INSERT INTO checkpoints VALUES (?)", [("chat-1",), ("chat-2",), ("chat-1",)])
    conn.commit()
    conn.close()
    asyncio.run(usage.record(222, "openai:gpt-4o-mini", 10, 5, 0.001, ts=time.time()))

    for path in ("/api/webapp/admin/status", "/api/webapp/dashboard"):
        r = c.get(path, headers=_headers(111))
        assert r.status_code == 200
        data = r.json()
        assert data["usage"]["total_tokens"] == 15
        assert data["usage"]["by_model"][0]["model"] == "openai:gpt-4o-mini"
        assert data["conversations"] == 2


async def test_on_text_passes_user_language_and_persona_context(settings, tmp_path):
    from agenttg.telegram import handlers as h

    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "settings.db")
    await deps.settings_store.setup()
    await deps.settings_store.set(222, language="en", persona_name="استاد", persona_tone="رسمی")
    from tests.test_telegram_handlers import FakeBot

    await h.on_text(deps, 5, 222, "hello", FakeBot())
    context = deps.graph.calls[0][2]
    assert context["language"] == "en"
    assert context["persona_name"] == "استاد"
    assert context["persona_tone"] == "رسمی"


def test_build_system_prompt_language_rule():
    from agenttg.config import PersonaSettings
    from agenttg.prompts import build_system_prompt

    fa = build_system_prompt(PersonaSettings(), "", "زمان")
    en = build_system_prompt(PersonaSettings(), "", "زمان", language="en")
    assert "English" not in fa
    assert "English" in en


def test_estimate_cost_uses_1xai_irt_pricing():
    pricing = {"gpt-4o-mini": [50698, 202791], "qwen3.7-flash": [10140, 43938]}
    assert estimate_cost("gpt-4o-mini", 1_000_000, 1_000_000, pricing) == 253489.0
    assert estimate_cost("qwen3.7-flash", 1_000_000, 1_000_000, pricing) == 54078.0


def test_usage_callback_records_from_worker_thread(tmp_path):
    import threading

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    store = UsageStore(tmp_path / "usage.db")
    asyncio.run(store.setup())
    callback = UsageCallback(store, user_id=222, pricing={"gpt-4o-mini": [0.5, 2.0]})
    message = AIMessage(
        content="سلام",
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        response_metadata={"model_name": "gpt-4o-mini"},
    )
    result = LLMResult(generations=[[ChatGeneration(message=message)]], llm_output={"model_name": "gpt-4o-mini"})
    worker = threading.Thread(target=callback.on_llm_end, args=(result,))
    worker.start()
    worker.join()
    summary = asyncio.run(store.summary(7))
    assert summary["total_input"] == 10
    assert summary["total_output"] == 5
    assert summary["total_cost"] > 0


def test_dashboard_usage_includes_currency_irt(settings, tmp_path):
    settings.models.pricing = {"gpt-4o-mini": [50698, 202791]}
    settings.models.pricing_currency = "IRT"
    c, deps, usage = _client_with_stores(settings, tmp_path)
    asyncio.run(usage.record(222, "gpt-4o-mini", 1_000_000, 1_000_000, 253489.0))
    r = c.get("/api/webapp/admin/status", headers=_headers(111))
    assert r.status_code == 200
    data = r.json()
    assert data["usage"]["currency"] == "IRT"
    assert data["usage"]["total_cost"] == 253489.0
