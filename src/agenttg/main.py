"""Entrypoint: config → SQLite persistence → graph → PTB polling."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite import AsyncSqliteStore

from agenttg.agent import Deps, build_graph
from agenttg.config import Settings, load_settings
from agenttg.memory import MemoryStore
from agenttg.telegram.app import build_application


async def build_deps(settings: Settings) -> Deps:
    path = Path(settings.db.sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    saver_cm = AsyncSqliteSaver.from_conn_string(str(path))
    checkpointer = await saver_cm.__aenter__()
    await checkpointer.setup()
    store_cm = AsyncSqliteStore.from_conn_string(str(path))
    store = await store_cm.__aenter__()
    await store.setup()
    graph = await build_graph(settings, checkpointer, store)
    return Deps(
        settings=settings,
        graph=graph,
        memory=MemoryStore(store),
        checkpointer=checkpointer,
        store=store,
        resources=[saver_cm, store_cm],
    )


def load_env_file(path: Path = Path(".env")) -> None:
    """بارگذاری سادهٔ .env (بدون بازنویسی متغیرهای موجود)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


async def _amain() -> None:
    load_env_file()
    settings = load_settings(Path(os.environ.get("AGENTTG_CONFIG", "config.yaml")))
    deps = await build_deps(settings)
    app = build_application(settings, deps)

    webapp_server = None
    if settings.webapp.enabled:
        import uvicorn

        from agenttg.webapp.api import create_webapp

        webapp_server = uvicorn.Server(
            uvicorn.Config(
                create_webapp(deps),
                host=settings.webapp.host,
                port=settings.webapp.port,
                log_level="warning",
            )
        )

    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)
        if webapp_server is not None:
            await webapp_server.serve()
        else:
            await asyncio.Event().wait()


def main() -> None:
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
