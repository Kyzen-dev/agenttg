"""FastAPI backend for the Telegram Mini App (settings / memories / dashboard)."""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from agenttg.agent import Deps
from agenttg.telegram.auth import is_admin
from agenttg.telegram.handlers import on_settings_toggle, voice_mode_of
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from agenttg.voice.cilla import CillaVoiceClient
from agenttg.webapp.security import InitDataError, validate_init_data


def create_webapp(deps: Deps) -> FastAPI:
    app = FastAPI(title="AgentTg Mini App", docs_url=None, redoc_url=None)

    def current_user(request: Request) -> dict:
        try:
            return validate_init_data(
                request.headers.get("X-Telegram-Init-Data", ""), deps.settings.bot.token
            )
        except InitDataError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.get("/api/webapp/settings")
    async def get_settings(user: dict = Depends(current_user)):
        uid = user["id"]
        return {
            "voice_mode": voice_mode_of(deps, uid),
            "voice_model": deps.settings.voice.model,
            "voice_name": deps.settings.voice.voice,
            "main_model": deps.settings.models.main,
            "persona": {"name": deps.settings.persona.name, "tone": deps.settings.persona.tone},
            "is_admin": is_admin(deps.settings, uid),
        }

    @app.post("/api/webapp/settings")
    async def update_settings(payload: dict, user: dict = Depends(current_user)):
        mode = payload.get("voice_mode")
        if mode is not None and not await on_settings_toggle(deps, mode, user["id"]):
            raise HTTPException(status_code=400, detail="حالت نامعتبر")
        return {"ok": True}

    @app.get("/api/webapp/memories")
    async def list_memories(user: dict = Depends(current_user)):
        facts = await deps.memory.list_facts(user["id"])
        return [{"key": f.key, "text": f.text, "category": f.category} for f in facts]

    @app.delete("/api/webapp/memories/{key}")
    async def delete_memory(key: str, user: dict = Depends(current_user)):
        ok = await deps.memory.forget_by_id(user["id"], key)
        return {"ok": ok}

    @app.get("/api/webapp/dashboard")
    async def dashboard(user: dict = Depends(current_user)):
        if not is_admin(deps.settings, user["id"]):
            raise HTTPException(status_code=403, detail="⛔ فقط مالک")
        try:
            voice_status = await CillaVoiceClient(deps.settings.voice.cilla_base_url).status()
        except Exception:
            voice_status = {"status": "down"}
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        return {
            "models": {"main": deps.settings.models.main, "utility": deps.settings.models.utility},
            "voice_service": voice_status,
            "mcp_servers": list(deps.settings.mcp_servers),
            "audit": await audit.recent(5),
            "users": {
                "allowed": len(deps.settings.bot.allowed_user_ids),
                "admins": len(deps.settings.bot.admin_ids),
            },
        }

    static_dir = Path(__file__).parent / "static"
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app
