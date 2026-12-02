"""Entrypoint: config → SQLite persistence → graph → PTB polling."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite import AsyncSqliteStore

from agenttg.agent import Deps, build_graph
from agenttg.briefing import daily_briefing_loop
from agenttg.config import Settings, load_env_file, load_settings
from agenttg.docs.store import DocumentStore, documents_db_path
from agenttg.memory import MemoryStore
from agenttg.reminders import ReminderStore, reminder_scheduler_loop, reminders_db_path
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
        reminders=ReminderStore(reminders_db_path(settings)),
        docs=DocumentStore(documents_db_path(settings)),
        resources=[saver_cm, store_cm],
    )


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
        asyncio.create_task(daily_briefing_loop(deps, app.bot))
        asyncio.create_task(reminder_scheduler_loop(deps.reminders, app.bot))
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
