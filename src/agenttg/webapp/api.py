"""FastAPI backend for the Telegram Mini App (settings / memories / dashboard)."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
from pathlib import Path

import aiosqlite
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agenttg.agent import Deps
from agenttg.payments import (
    handle_online_callback,
    process_card_sms,
    verify_webhook_secret,
)
from agenttg.telegram.auth import is_admin, is_allowed
from agenttg.telegram.handlers import on_model_set, on_settings_toggle, user_model_options, voice_mode_of
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.server import actions_db_path
from agenttg.usage import empty_summary
from agenttg.voice.cilla import CillaVoiceClient, VoiceUnavailableError
from agenttg.voice.spoken import prepare_spoken_text
from agenttg.webapp.security import InitDataError, media_token, validate_init_data, verify_media_token

ROOT = Path(__file__).resolve().parents[3]
WEBAPP_STARTED = time.time()
logger = logging.getLogger(__name__)


async def _count_conversations(db_path: Path) -> int:
    """تعداد گفتگوهای متمایز ذخیره‌شده در checkpointer (برای داشبورد)."""
    try:
        if not db_path.exists():
            return 0
        async with aiosqlite.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10) as db:
            async with db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='checkpoints'"
            ) as cur:
                if not await cur.fetchone():
                    return 0
            async with db.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints") as cur:
                row = await cur.fetchone()
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def create_webapp(deps: Deps) -> FastAPI:
    app = FastAPI(title="AgentTg Mini App", docs_url=None, redoc_url=None, openapi_url=None)

    def _require_admin(user: dict) -> None:
        if not is_admin(deps.settings, user["id"]):
            raise HTTPException(status_code=403, detail="⛔ فقط مالک ربات")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "font-src https://cdn.jsdelivr.net; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'self' https://telegram.org https://*.telegram.org; "
            "base-uri 'self'; object-src 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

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
            "credits": await deps.credits.balance(uid) if deps.credits is not None else 0,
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
        stored = await deps.settings_store.get(uid) if deps.settings_store is not None else {}
        return {
            "voice_mode": stored.get("voice_mode", voice_mode_of(deps, uid)),
            "voice_model": stored.get("tts_model", deps.settings.voice.model),
            "voice_name": stored.get("tts_voice", deps.settings.voice.voice),
            "main_model": deps.settings.models.main,
            "persona": {
                "name": stored.get("persona_name", deps.settings.persona.name),
                "tone": stored.get("persona_tone", deps.settings.persona.tone),
            },
            "language": stored.get("language", "fa"),
            "briefing_enabled": stored.get("briefing_enabled", "on") != "off",
            "model_spec": stored.get("model_spec", deps.settings.models.main),
            "is_admin": is_admin(deps.settings, uid),
        }

    @app.post("/api/webapp/settings")
    async def update_settings(payload: dict, user: dict = Depends(current_user)):
        mode = payload.get("voice_mode")
        if mode is not None and not await on_settings_toggle(deps, mode, user["id"]):
            raise HTTPException(status_code=400, detail="حالت نامعتبر")
        fields = {}
        if payload.get("tts_model") is not None:
            if payload["tts_model"] not in ("mini", "lite"):
                raise HTTPException(status_code=400, detail="مدل صوتی نامعتبر است")
            fields["tts_model"] = payload["tts_model"]
        if payload.get("tts_voice") is not None:
            if payload["tts_voice"] not in ("parisa.wav", "voice1.wav", "voice2.wav"):
                raise HTTPException(status_code=400, detail="صدای انتخاب‌شده نامعتبر است")
            fields["tts_voice"] = payload["tts_voice"]
        if payload.get("language") is not None:
            language = str(payload["language"]).strip().lower()
            if language not in ("fa", "en"):
                raise HTTPException(status_code=400, detail="زبان نامعتبر است")
            fields["language"] = language
        if payload.get("persona_name") is not None:
            name = str(payload["persona_name"]).strip()
            if not 1 <= len(name) <= 40:
                raise HTTPException(status_code=400, detail="نام دستیار باید بین ۱ تا ۴۰ کاراکتر باشد")
            fields["persona_name"] = name
        if payload.get("persona_tone") is not None:
            tone = str(payload["persona_tone"]).strip()
            if not 1 <= len(tone) <= 80:
                raise HTTPException(status_code=400, detail="لحن دستیار باید بین ۱ تا ۸۰ کاراکتر باشد")
            fields["persona_tone"] = tone
        if payload.get("briefing_enabled") is not None:
            raw_b = payload["briefing_enabled"]
            enabled = raw_b if isinstance(raw_b, bool) else str(raw_b).strip().lower() not in ("off", "false", "0")
            fields["briefing_enabled"] = "on" if enabled else "off"
        if payload.get("model_spec") is not None:
            allowed_specs = {spec for spec, _ in user_model_options(deps.settings)}
            if str(payload["model_spec"]) not in allowed_specs:
                raise HTTPException(status_code=400, detail="مدل انتخاب‌شده در دسترس نیست")
            fields["model_spec"] = str(payload["model_spec"])
        if payload.get("main_model") is not None:
            if not is_admin(deps.settings, user["id"]):
                raise HTTPException(status_code=403, detail="⛔ فقط مالک می‌تواند مدل را تغییر دهد")
            model_spec = str(payload["main_model"]).strip()
            if not model_spec:
                raise HTTPException(status_code=400, detail="نام مدل خالی است")
            message = await on_model_set(deps, model_spec, user["id"])
            if not message.startswith(("✅", "🤖")):
                raise HTTPException(status_code=400, detail=message)
        if fields and deps.settings_store is not None:
            await deps.settings_store.set(user["id"], **fields)
        return {"ok": True}

    @app.get("/api/webapp/memories")
    async def list_memories(user: dict = Depends(current_user)):
        facts = await deps.memory.list_facts(user["id"])
        return [
            {
                "key": f.key,
                "text": f.text,
                "category": f.category,
                "created_at": f.created_at.isoformat(),
            }
            for f in facts
        ]

    @app.post("/api/webapp/memories")
    async def add_memory(payload: dict, user: dict = Depends(current_user)):
        if not is_admin(deps.settings, user["id"]) and not deps.settings.bot.unlimited:
            allowed, retry_after = deps.rate_limiter.check(user["id"])
            if not allowed:
                raise HTTPException(status_code=429, detail=f"لطفاً {retry_after} ثانیه بعد دوباره تلاش کنید")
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
        charged = False
        if not is_admin(deps.settings, user["id"]) and not deps.settings.bot.unlimited:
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
        if (
            not deps.settings.bot.unlimited
            and not is_admin(deps.settings, user["id"])
            and deps.credits is not None
        ):
            if not await deps.credits.spend(user["id"], 1, "webapp_tts"):
                raise HTTPException(status_code=402, detail="⭐ اعتبار کافی نیست؛ در ربات /buy را بزن.")
            charged = True
        try:
            async with deps.voice_lock:
                wav = await CillaVoiceClient(deps.settings.voice.cilla_base_url).synthesize(
                    text, model=model, voice=voice
                )
        except Exception as exc:
            if charged and deps.credits is not None:
                await deps.credits.add(user["id"], 1, "refund:webapp_tts")
            if not isinstance(exc, VoiceUnavailableError):
                logger.warning("webapp tts failed unexpectedly: %s", exc)
            raise HTTPException(status_code=503, detail="سرویس صوتی در دسترس نیست") from exc
        if deps.voice_assets is not None:
            try:
                await deps.voice_assets.add(user["id"], wav, raw_text, model, voice)
            except Exception:
                pass
        return Response(content=wav, media_type="audio/wav")

    @app.delete("/api/webapp/memories/{key}")
    async def delete_memory(key: str, user: dict = Depends(current_user)):
        ok = await deps.memory.forget_by_id(user["id"], key)
        return {"ok": ok}

    @app.get("/api/webapp/voice-history")
    async def voice_history(user: dict = Depends(current_user)):
        if deps.voice_assets is None:
            return []
        rows = await deps.voice_assets.list(user["id"])
        token = deps.settings.bot.token
        result = []
        for row in rows:
            expires, signature = media_token(token, user["id"], row["id"])
            result.append({
                "id": row["id"],
                "text": row["text"],
                "model": row["model"],
                "voice": row["voice"],
                "duration": row["duration"],
                "size": row["size"],
                "created": row["created"],
                "url": f"/api/webapp/voice/{row['id']}?uid={user['id']}&exp={expires}&sig={signature}",
            })
        return result

    @app.get("/api/webapp/voice/{asset_id}")
    async def voice_file(asset_id: str, uid: int = 0, exp: int = 0, sig: str = ""):
        if deps.voice_assets is None or not verify_media_token(
            deps.settings.bot.token, uid, asset_id, exp, sig
        ):
            raise HTTPException(status_code=403, detail="لینک رسانه منقضی یا نامعتبر است")
        asset = await deps.voice_assets.get(uid, asset_id)
        if asset is None or not Path(asset["path"]).exists():
            raise HTTPException(status_code=404, detail="فایل صوتی پیدا نشد")
        return FileResponse(asset["path"], media_type="audio/wav", filename=f"{asset_id}.wav")

    @app.delete("/api/webapp/voice/{asset_id}")
    async def delete_voice(asset_id: str, user: dict = Depends(current_user)):
        if deps.voice_assets is None:
            raise HTTPException(status_code=404, detail="فایل صوتی پیدا نشد")
        ok = await deps.voice_assets.delete(user["id"], asset_id)
        return {"ok": ok}

    async def _usage_and_conversations():
        usage = (
            await deps.usage_store.summary(7)
            if deps.usage_store is not None
            else empty_summary(7)
        )
        usage = {**usage, "currency": deps.settings.models.pricing_currency}
        conversations = await _count_conversations(Path(deps.settings.db.sqlite_path))
        return usage, conversations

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
        usage, conversations = await _usage_and_conversations()
        return {
            "models": {"main": deps.settings.models.main, "utility": deps.settings.models.utility},
            "voice_service": voice_status,
            "mcp_servers": list(deps.settings.mcp_servers),
            "audit": await audit.recent(5),
            "users": {
                "allowed": len(deps.settings.bot.allowed_user_ids),
                "admins": len(deps.settings.bot.admin_ids),
            },
            "usage": usage,
            "conversations": conversations,
        }

    @app.get("/api/webapp/admin/status")
    async def admin_status(user: dict = Depends(current_user)):
        _require_admin(user)
        try:
            voice_status = await CillaVoiceClient(deps.settings.voice.cilla_base_url).status()
        except Exception:
            voice_status = {"status": "down"}
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        logs = ROOT / "logs"
        hb = logs / "bot.heartbeat"
        wd = logs / "watchdog.heartbeat"
        now = time.time()
        usage, conversations = await _usage_and_conversations()
        return {
            "models": {"main": deps.settings.models.main, "utility": deps.settings.models.utility},
            "voice_service": voice_status,
            "mcp_servers": list(deps.settings.mcp_servers),
            "audit": await audit.recent(50),
            "users": {
                "admins": list(deps.settings.bot.admin_ids),
                "allowed": list(deps.settings.bot.allowed_user_ids),
            },
            "uptime_s": int(now - WEBAPP_STARTED),
            "heartbeat_age": round(now - hb.stat().st_mtime, 1) if hb.exists() else None,
            "watchdog_age": round(now - wd.stat().st_mtime, 1) if wd.exists() else None,
            "public_url": deps.settings.webapp.public_url,
            "usage": usage,
            "conversations": conversations,
        }

    @app.get("/api/webapp/admin/logs")
    async def admin_logs(source: str = "agenttg", lines: str = "80", user: dict = Depends(current_user)):
        _require_admin(user)
        try:
            count = max(10, min(int(lines), 200))
        except (TypeError, ValueError):
            count = 80
        logs = ROOT / "logs"
        if source == "watchdog":
            path = logs / "watchdog.log"
        elif source == "bot":
            candidates = sorted(logs.glob("bot-*.err.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            path = candidates[0] if candidates else None
        else:
            path = logs / "agenttg.log"
        if path is None or not path.exists():
            return {"source": source, "lines": []}
        try:
            content = path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
        except OSError:
            content = []
        return {"source": source, "path": path.name, "lines": content}

    @app.post("/api/webapp/admin/restart")
    async def admin_restart(payload: dict, user: dict = Depends(current_user)):
        _require_admin(user)
        target = str(payload.get("target", "bot")).lower()
        if target not in ("bot", "cilla", "all"):
            raise HTTPException(status_code=400, detail="هدف نامعتبر است")
        logs = ROOT / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        wd = logs / "watchdog.heartbeat"
        if not wd.exists() or time.time() - wd.stat().st_mtime > 180:
            raise HTTPException(status_code=503, detail="watchdog فعال نیست؛ از AgentTg-Control.bat استفاده کن")
        (logs / "control.request").write_text(target, encoding="ascii")
        return {"ok": True, "target": target, "message": "درخواست ثبت شد؛ تا ۶۰ ثانیه اعمال می‌شود."}

    @app.post("/api/webapp/admin/backup")
    async def admin_backup(user: dict = Depends(current_user)):
        _require_admin(user)
        script = ROOT / "scripts" / "backup.py"
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, str(script)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"اجرای بکاپ ناموفق بود: {type(exc).__name__}") from exc
        lines = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()[-10:]
        if proc.returncode != 0:
            raise HTTPException(status_code=500, detail="بکاپ ناموفق بود")
        return {"ok": True, "lines": lines}

    @app.get("/api/webapp/admin/credits")
    async def admin_credit_list(user: dict = Depends(current_user)):
        _require_admin(user)
        ids = sorted(set(list(deps.settings.bot.admin_ids) + list(deps.settings.bot.allowed_user_ids)))
        rows = []
        for uid in ids:
            balance = await deps.credits.balance(uid) if deps.credits is not None else 0
            rows.append({"user_id": uid, "credits": balance})
        return rows

    @app.post("/api/webapp/admin/credits")
    async def admin_credit_add(payload: dict, user: dict = Depends(current_user)):
        _require_admin(user)
        try:
            target = int(payload.get("user_id"))
            amount = int(payload.get("amount"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="شناسه و مقدار باید عددی باشند") from exc
        if target <= 0:
            raise HTTPException(status_code=400, detail="شناسهٔ کاربر نامعتبر است")
        if amount <= 0 or amount > 10000:
            raise HTTPException(status_code=400, detail="مقدار اعتبار باید بین ۱ تا ۱۰۰۰۰ باشد")
        if deps.credits is None:
            raise HTTPException(status_code=503, detail="سامانهٔ اعتبار آماده نیست")
        reason = str(payload.get("reason") or "manual")[:60]
        balance = await deps.credits.add(target, amount, f"admin:{user['id']}:{reason}")
        audit = AuditLog(actions_db_path(deps.settings))
        await audit.setup()
        await audit.record(user["id"], "admin_credit", str(target), "done", params=f"+{amount} {reason}")
        return {"ok": True, "user_id": target, "credits": balance}

    def _payment_page(title: str, body: str) -> HTMLResponse:
        content = (
            "<!doctype html><html lang=\"fa\" dir=\"rtl\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{title}</title>"
            "<style>body{font-family:system-ui,Tahoma,sans-serif;background:#0f172a;color:#e2e8f0;"
            "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
            ".card{background:#1e293b;border-radius:16px;padding:28px;max-width:420px;text-align:center;"
            "box-shadow:0 8px 30px rgba(0,0,0,.35)}h1{font-size:1.25rem;margin:0 0 12px}"
            "p{line-height:1.9;margin:0;color:#cbd5e1}</style></head>"
            f"<body><div class=\"card\"><h1>{title}</h1><p>{body}</p></div></body></html>"
        )
        return HTMLResponse(content=content, status_code=200)

    @app.api_route("/api/payments/callback", methods=["GET", "POST"])
    @app.api_route("/api/payments/online/callback", methods=["GET", "POST"])
    async def payment_online_callback(request: Request):
        params = dict(request.query_params)
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    params.update(body)
            except Exception:
                pass
        try:
            result = await handle_online_callback(deps, params)
        except Exception as exc:
            logger.warning("online payment callback failed: %s", exc)
            result = {"ok": False, "message": "خطا در بررسی پرداخت."}
        if result.get("ok"):
            return _payment_page(
                "✅ پرداخت تأیید شد",
                "اعتبار به حساب شما اضافه شد. لطفاً به ربات تلگرام برگردید و /balance را بزنید.",
            )
        return _payment_page(
            "⚠️ پرداخت تأیید نشد",
            "اگر مبلغی از حساب شما کسر شده است، لطفاً به ربات برگردید، دکمهٔ «بررسی پرداخت» را بزنید "
            "یا از طریق /support پیگیری کنید.",
        )

    @app.post("/api/payments/card/webhook")
    async def payment_card_webhook(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        secret = (
            request.headers.get("X-Webhook-Secret")
            or request.query_params.get("secret")
            or payload.get("secret")
            or ""
        )
        if not verify_webhook_secret(deps.settings, secret):
            return JSONResponse(status_code=403, content={"ok": False, "detail": "secret نامعتبر است"})
        text = (
            payload.get("text")
            or payload.get("message")
            or payload.get("body")
            or payload.get("sms")
            or ""
        )
        if not str(text).strip():
            return JSONResponse(status_code=400, content={"ok": False, "detail": "متن پیامک خالی است"})
        dedupe = str(payload.get("id") or payload.get("message_id") or "") or None
        try:
            result = await process_card_sms(
                deps, None, str(text), source="webhook", dedupe_key=dedupe
            )
        except Exception as exc:
            logger.warning("card webhook processing failed: %s", exc)
            return JSONResponse(status_code=500, content={"ok": False, "detail": "خطای پردازش"})
        return JSONResponse(content=result)

    static_dir = Path(__file__).parent / "static"
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app
