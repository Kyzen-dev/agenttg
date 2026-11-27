"""Live smoke test: real config → real graph → one LLM response (needs API keys)."""
import asyncio
from pathlib import Path

from langchain_core.messages import HumanMessage

from agenttg.config import load_settings
from agenttg.main import build_deps, load_env_file


async def main() -> None:
    load_env_file()
    settings = load_settings(Path("config.yaml"))
    deps = await build_deps(settings)
    result = await deps.graph.ainvoke(
        {"messages": [HumanMessage("فقط بگو اتصال برقرار است")]},
        config={"configurable": {"thread_id": "live-smoke"}},
        context={"user_id": settings.bot.admin_ids[0] if settings.bot.admin_ids else 0},
    )
    print("GRAPH_OK", repr(result["messages"][-1].content))


if __name__ == "__main__":
    asyncio.run(main())
