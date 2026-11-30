"""FastAPI backend for the Telegram Mini App (settings / memories / dashboard)."""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

from agenttg.agent import Deps
from agenttg.telegram.auth import is_admin, is_allowed
from agenttg.telegram.handlers import on_settings_toggle, voice_mode_of
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text
from agenttg.webapp.security import InitDataError, validate_init_data


def create_webapp(deps: Deps) -> FastAPI:
    app = FastAPI(title="AgentTg Mini App", docs_url=None, redoc_url=None)

    def current_user(request: Request) -> dict:
        try:
            user = validate_init_data(
                request.headers.get("X-Telegram-Init-Data", ""), deps.settings.bot.token
            )
        except InitDataError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        if not is_allowed(deps.settings, user["id"]):
            raise HTTPException(status_code=403, detail="⛔ دسترسی ندارید")
        return user

    @app.get("/api/webapp/home")
    async def home(user: dict = Depends(current_user)):
        uid = user["id"]
        admin = is_admin(deps.settings, uid)
        try:
            voice_status = await CillaVoiceClient(deps.settings.voice.cilla_base_url).status()
        except Exception:
            voice_status = {"status": "down"}
        data = {
            "models": {"main": deps.settings.models.main, "utility": deps.settings.models.utility},
            "voice_service": voice_status,
            "mcp_servers": list(deps.settings.mcp_servers),
            "is_admin": admin,
        }
        if admin:
            audit = AuditLog(actions_db_path(deps.settings))
            await audit.setup()
            data["audit"] = await audit.recent(5)
            data["users"] = {
                "allowed": len(deps.settings.bot.allowed_user_ids),
                "admins": len(deps.settings.bot.admin_ids),
            }
        return data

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

    @app.post("/api/webapp/memories")
    async def add_memory(payload: dict, user: dict = Depends(current_user)):
        text = str(payload.get("text", "")).strip()
        if not text:
            raise HTTPException(status_code=400, detail="متن حافظه خالی است")
        if len(text) > 500:
            raise HTTPException(status_code=400, detail="متن حافظه نباید بیشتر از ۵۰۰ کاراکتر باشد")
        category = str(payload.get("category", "عمومی")).strip() or "عمومی"
        if len(category) > 40:
            raise HTTPException(status_code=400, detail="نام دسته خیلی بلند است")
        key = await deps.memory.remember(user["id"], text, category)
        return {"key": key, "text": text, "category": category}

    @app.post("/api/webapp/tts")
    async def tts(payload: dict, user: dict = Depends(current_user)):
        if not is_admin(deps.settings, user["id"]):
            allowed, retry_after = deps.rate_limiter.check(user["id"])
            if not allowed:
                raise HTTPException(status_code=429, detail=f"لطفاً {retry_after} ثانیه بعد دوباره تلاش کنید")
        raw_text = str(payload.get("text", "")).strip()
        if not raw_text:
            raise HTTPException(status_code=400, detail="متن برای تولید صدا خالی است")
        if len(raw_text) > 600:
            raise HTTPException(status_code=400, detail="برای تست صوتی، متن حداکثر ۶۰۰ کاراکتر باشد")
        model = payload.get("model", deps.settings.voice.model)
        if model not in ("mini", "lite"):
            raise HTTPException(status_code=400, detail="مدل صوتی نامعتبر است")
        voice = str(payload.get("voice", deps.settings.voice.voice))
        if voice not in ("parisa.wav", "voice1.wav", "voice2.wav"):
            raise HTTPException(status_code=400, detail="صدای انتخاب‌شده نامعتبر است")
        text = prepare_spoken_text(raw_text)
        if not text:
            raise HTTPException(
                status_code=400,
                detail="فقط متن فارسی پشتیبانی می‌شود؛ کلمات انگلیسی و ایموجی حذف می‌شوند",
            )
        try:
            async with deps.voice_lock:
                wav = await CillaVoiceClient(deps.settings.voice.cilla_base_url).synthesize(
                    text, model=model, voice=voice
                )
        except VoiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail="سرویس صوتی در دسترس نیست") from exc
        return Response(content=wav, media_type="audio/wav")

    @app.delete("/api/webapp/memories/{key}")
    async def delete_memory(key: str, user: dict = Depends(current_user)):
        ok = await deps.memory.forget_by_id(user["id"], key)
        return {"ok": ok}

    @app.get("/api/webapp/voice-history")
    async def voice_history(user: dict = Depends(current_user)):
        try:
            rows = await CillaVoiceClient(deps.settings.voice.cilla_base_url).history(30)
        except VoiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail="سرویس صوتی در دسترس نیست") from exc
        base = deps.settings.voice.cilla_base_url.rstrip("/")
        return [
            {
                "filename": row["filename"],
                "created": row.get("created", ""),
                "duration": row.get("duration", 0),
                "size_kb": row.get("size_kb", 0),
                "play_url": f"{base}/api/outputs/{row['filename']}",
            }
            for row in rows
        ]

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
