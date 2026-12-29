"""Entrypoint: config → SQLite persistence → graph → PTB polling."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite import AsyncSqliteStore

from agenttg.agent import Deps, build_graph
from agenttg.briefing import daily_briefing_loop
from agenttg.config import Settings, load_env_file, load_settings
from agenttg.docs.store import DocumentStore, documents_db_path
from agenttg.economy import CreditStore
from agenttg.feedback import FeedbackStore
from agenttg.growth import GrowthStore
from agenttg.images.assets import ImageAssetStore
from agenttg.memory import MemoryStore
from agenttg.payments import PaymentStore, payments_loop
from agenttg.reminders import ReminderStore, reminder_scheduler_loop, reminders_db_path
from agenttg.support import SupportStore
from agenttg.telegram.app import build_application, initialize_runtime
from agenttg.usage import UsageStore
from agenttg.user_settings import UserSettingsStore
from agenttg.voice.assets import VoiceAssetStore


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
    vision_graph = None
    if settings.models.vision_model and settings.models.vision_model != settings.models.main:
        from agenttg.models_registry import build_model_for_spec

        vision_graph = await build_graph(
            settings, checkpointer, store,
            model=build_model_for_spec(settings, settings.models.vision_model),
        )
    settings_store = UserSettingsStore(Path(settings.db.sqlite_path).parent / "user_settings.db")
    await settings_store.setup()
    credits = CreditStore(Path(settings.db.sqlite_path).parent / "credits.db")
    await credits.setup()
    payments = PaymentStore(Path(settings.db.sqlite_path).parent / "payments.db")
    await payments.setup()
    voice_assets = VoiceAssetStore(
        Path(settings.db.sqlite_path).parent / "voice_assets.db",
        Path(settings.db.sqlite_path).parent / "voice-assets",
    )
    await voice_assets.setup()
    image_assets = ImageAssetStore(
        Path(settings.db.sqlite_path).parent / "image_assets.db",
        Path(settings.db.sqlite_path).parent / "images",
    )
    await image_assets.setup()
    usage_store = UsageStore(Path(settings.db.sqlite_path).parent / "usage.db")
    await usage_store.setup()
    await usage_store.prune()
    feedback_store = FeedbackStore(Path(settings.db.sqlite_path).parent / "feedback.db")
    await feedback_store.setup()
    support_store = SupportStore(Path(settings.db.sqlite_path).parent / "support.db")
    await support_store.setup()
    growth_store = GrowthStore(Path(settings.db.sqlite_path).parent / "growth.db")
    await growth_store.setup()
    return Deps(
        settings=settings,
        graph=graph,
        memory=MemoryStore(store),
        checkpointer=checkpointer,
        store=store,
        reminders=ReminderStore(reminders_db_path(settings)),
        docs=DocumentStore(documents_db_path(settings)),
        settings_store=settings_store,
        credits=credits,
        payments=payments,
        voice_assets=voice_assets,
        usage_store=usage_store,
        feedback=feedback_store,
        support=support_store,
        growth=growth_store,
        image_assets=image_assets,
        vision_graph=vision_graph,
        resources=[saver_cm, store_cm],
    )


def _setup_logging() -> None:
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        log_dir / "agenttg.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[file_handler, console], force=True)
    for noisy in ("httpx", "httpcore", "telegram", "aiosqlite"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def _heartbeat() -> None:
    path = Path("logs/bot.heartbeat")
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(int(time.time())), encoding="utf-8")
        except OSError:
            pass
        await asyncio.sleep(15)


def _ensure_proxy_env() -> None:
    """Windows registry proxy is ignored when NO_PROXY is set; mirror it into env."""
    if os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"):
        return
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except Exception:
        return
    if not enabled or not server:
        return
    proxy = server if "://" in server else "http://" + server
    os.environ.setdefault("HTTP_PROXY", proxy)
    os.environ.setdefault("HTTPS_PROXY", proxy)


async def _amain() -> None:
    _setup_logging()
    _ensure_proxy_env()
    Path("logs/bot.heartbeat").write_text(str(int(time.time())), encoding="utf-8")
    heartbeat_task = asyncio.create_task(_heartbeat())
    load_env_file()
    settings = load_settings(Path(os.environ.get("AGENTTG_CONFIG", "config.yaml")))
    deps = await build_deps(settings)
    if deps.reminders is not None:
        await deps.reminders.prune()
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
        await initialize_runtime(app)
        await app.updater.start_polling(drop_pending_updates=True)
        asyncio.create_task(daily_briefing_loop(deps, app.bot))
        asyncio.create_task(reminder_scheduler_loop(deps.reminders, app.bot))
        asyncio.create_task(payments_loop(deps, app.bot))
        try:
            if webapp_server is not None:
                await webapp_server.serve()
            else:
                await asyncio.Event().wait()
        finally:
            if app.updater.running:
                await app.updater.stop()
            if app.running:
                await app.stop()
            heartbeat_task.cancel()


def main() -> None:
    while True:
        try:
            asyncio.run(_amain())
            return
        except KeyboardInterrupt:
            return
        except Exception as exc:
            logging.getLogger("agenttg.main").exception("agenttg crashed; retrying in 10s: %s", exc)
            time.sleep(10)


if __name__ == "__main__":
    main()
