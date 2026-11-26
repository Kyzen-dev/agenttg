"""Smoke: config → graph → app wiring, plus real SQLite persistence setup."""
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agenttg.agent import Deps, build_graph
from agenttg.config import load_settings
from agenttg.main import build_deps
from agenttg.memory import MemoryStore
from agenttg.telegram.app import build_application
from tests.test_agent_core import ScriptedChatModel


async def test_e2e_config_to_graph_to_app(config_path):
    settings = load_settings(config_path)
    model = ScriptedChatModel(responses=[AIMessage(content="سلام از e2e")])
    graph = await build_graph(settings, InMemorySaver(), InMemoryStore(), model=model, utility_model=model)
    result = await graph.ainvoke(
        {"messages": [HumanMessage("سلام")]},
        config={"configurable": {"thread_id": "chat-9"}},
        context={"user_id": 111},
    )
    assert result["messages"][-1].content == "سلام از e2e"
    deps = Deps(settings=settings, graph=graph, memory=MemoryStore(InMemoryStore()), checkpointer=None, store=None)
    app = build_application(settings, deps)
    assert app.handlers[0]


async def test_build_deps_with_real_sqlite(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    settings.db.sqlite_path = tmp_path / "e2e.db"
    deps = await build_deps(settings)
    assert deps.graph is not None
    assert deps.checkpointer is not None
    assert deps.store is not None
