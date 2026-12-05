# AGENTS.md — AgentTg

دستیار هوشمند تلگرام: PTB (polling) + LangGraph `create_agent` + SQLite persistence + سرویس صوتی Cilla (HTTP) + Mini App. پروژهٔ تک‌پکیج Python با layout `src/`.

## Commands

```powershell
# نصب (venv را ترجیحاً خارج از Documents بسازید — OneDrive/AV فایل‌های اجرایی را قفل می‌کند)
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"
uv sync

# تست کامل (همیشه با uv run — نه shim خام، نه base python + PYTHONPATH)
uv run python -m pytest tests/ -q

# lint — ruff.exe داخل پروژه گاهی قفل است؛ کپی در Temp اجرا شود
& "$env:LOCALAPPDATA\Temp\opencode\ruff-x.exe" check .

# اجرای ربات
uv run python -m agenttg.main          # AGENTTG_CONFIG=config.yaml + envها (BOT_TOKEN و…)

# سرور telegram-actions (MCP) — stdio پیش‌فرض، http با TG_ACTIONS_TRANSPORT=http
uv run python -m agenttg.telegram_actions.server

# گیت کیفیت STT (وزن‌ها و سرویس Cilla لازم)
uv run python scripts/benchmark_stt.py --samples data/stt-samples --engines cilla fw
```

## Architecture

- `config.py` — Settings تایپ‌شده از YAML یک‌فایلی + `${ENV_VAR}` (الزامی) و متغیرهای اختیاری در `OPTIONAL_ENV_VARS` (نبودن → None). `.env` فقط در `main.load_env_file` خوانده می‌شود.
- `agent.py` — `build_graph(settings, checkpointer, store, *, model, utility_model, summarize_messages, keep_messages)`: create_agent + `SummarizationMiddleware` + `MemoryInjectionMiddleware` (request.override(system_message=...)) + ابزارهای MCP. `Deps` دیتاکلاس مرکزی: user_state، resources، chat_locks (lock_for)، rate_limiter (۸/دقیقه و ۶۰/ساعت per-user)، voice_lock (تک‌پردازش STT/TTS). `thread_id_for(chat_id)` + `current_thread(deps, chat_id)` (پسوند /new).
- `models_registry.py` — `init_chat_model` + پیشوند `openai-compatible:` (base_url اجباری، api_key اختیاری `"local-no-key"`) + `max_retries=2` بومی provider (بدون RunnableRetry که bind_tools را می‌شکند) + `with_fallbacks`.
- `memory.py` — `MemoryStore` روی BaseStore (namespace=("memories", user_id))؛ remember→key (uuid)، list (تازه‌ترین اول، timestamp اکیداً افزایشی برای ویندوز)، forget_by_id/forget، injection_text با بودجهٔ ۳۰۰/fact و ۲۰۰۰ جمع.
- `tools/` — datetime شمسی (اعداد فارسی)، web_search (Tavily→DDG، timeout، clamp)، fetch_url (ضد SSRF: اعتبارسنجی IP در هر ریدایرکت + سقف بایت)، memory_tools (ToolRuntime).
- `streaming.py` — ResponseStreamer: edit-in-place، throttle ۲s، chunk بر اساس **UTF-16** (نه code point)، `_retrying` برای همهٔ send/edit (RetryAfter).
- `telegram/` — `app.py` wiring (TypeHandler auth در group=-1، هندلرها، callback router، post_init با ژورنال+approvals+set_my_commands+menu button)؛ `handlers.py` منطق خالص (on_text با فیلتر `langgraph_node=="model"` و دکمهٔ توقف و lock و last_failed_text)؛ `voice_handlers.py` ویس→رونویسی نمایش‌داده‌شده→agent→TTS.
- `telegram_actions/` — سرور FastMCP `server.py` (۱۳ ابزار): safety سه‌سطحی در `safety.py`، approvals کراس‌پروسس روی SQLite (`approvals.py`)، audit (`audit.py`)، ژورنال گروه (`journal.py` — Bot API تاریخچه ندارد، خودمان ثبت می‌کنیم). DB جدا: `actions.db`.
- `webapp/` — `security.py` (HMAC initData + auth_date)، `api.py` (FastAPI: home/settings/memories/dashboard + POST memories + POST tts + StaticFiles)، `static/` (vanilla JS، RTL، Vazirmatn، theme variables تلگرام). header احراز: `X-Telegram-Init-Data`.
- `mcp_client.py` — `load_mcp_tools` با ایزولاسیون خطای per-server (MCPAdapter از langchain[mcp]).
- `reminders.py` — `ReminderStore` روی SQLite (`reminders.db`) + `ReminderScheduler` و `reminder_scheduler_loop` برای dueها (once/daily/weekly)؛ بازیابی پس از restart.
- `briefing.py` — `build_briefing/send_briefing` (یادآورهای امروز + اخبار AI) و `daily_briefing_loop` ساعت ۹:۰۰ تهران.
- `telegram/reminder_handlers.py` — `/reminders` با دکمهٔ 🗑؛ `tools/reminder_tools.py` — `create_reminder/list_reminders` با ToolRuntime (chat_id/user_id/reminder_store).
- `telegram/inline_handlers.py` — InlineQueryHandler با پاسخ فوریِ «در حال آمادهسازی» و ChosenInlineResultHandler برای ویرایش پیام inline با جواب کامل (بدون timeout تلگرام).
- `telegram/tts_handlers.py` — `/tts` با انتخاب Mini/Lite و صدا (بدون Mini App)؛ `handlers.on_memory_text` برای `/memory → ➕`.
- `docs/` — `extract.py` (TXT/PDF/DOCX) و `store.py` (chunkها در SQLite، جستجو و نقل قول بر اساس صفحه، جداسازی user_id).
- `tools/document_tools.py` + `telegram/document_handlers.py` — ابزار `search_document` و دستورات `/docs` و `/forgetdoc`.
- `images/client.py` — متد `edit` با image-to-image (`input_references` در `/images/generations`)؛ پرامپت قبل از مدل توسط `prompt_engineering.py` تقویت میشود.
- `telegram/progress.py` — کارت پیشرفت تکپیامی با مرحله، نوار پیشرفت، زمان سپریشده، chat action مکرر، لغو و خطای تمیز.
- `scripts/watchdog.ps1` — هر ۶۰ ثانیه AgentTg/Cilla/Cloudflare را چک و restart می‌کند و URL تونل را با `update_miniapp_url.py` اصلاح می‌کند.

## Critical constraints

- رشته‌های فارسی: ZWNJ (U+200C) و اعداد فارسی در UI حفظ شود؛ **هرگز متن فارسی را با PowerShell (Set-Content/Get-Content) بازنویسی نکنید** — encoding خراب می‌شود. فقط ابزار write/edit.
- Cilla فقط HTTP (`/api/stt`، `/api/tts/stream`)؛ نرمال‌سازش لاتین را حذف می‌کند → `spoken.prepare_spoken_text` قبل از TTS (کوتاه ≤۶۰۰ کاراکتر، مرز جمله). وزن‌های Cilla لایسنس CC BY-NC دارند.
- خطا به کاربر: همیشه فارسی انسانی، بدون stack trace؛ سرویس صوتی down ≠ توقف مسیر متنی.
- پیام >۴۰۹۶: chunk در streaming.py. callback_data ≤۶۴ بایت (برای حافظه از key استفاده می‌شود، نه متن).
- خلاصه‌سازی تاریخچه: خروجی `SummarizationMiddleware.before_model` نباید به استریم کاربر برسد (فیلتر langgraph_node).
- `asyncio.Lock` per chat برای graph (checkpoint مشترک). stop:gen با flag در user_state.
- تست‌ها آفلاین: ScriptedChatModel (tests/test_agent_core.py)، FakeBot، respx، fastmcp.Client in-memory، TestClient. ruff: E501 و B008(فقط webapp/api.py) نادیده گرفته می‌شود.

## Spec / Plans / Ledger

- Spec: `docs/superpowers/specs/2026-11-26-agenttg-design.md` (v1.1)
- Plans: `docs/superpowers/plans/` (A هسته ✅ · B صوت ✅ · C MCP ✅ · D MiniApp ✅ · E استقرار — خارج از دامنهٔ فعلی)
- Ledger: `.superpowers/sdd/2026-11-26-agenttg-phase-a-core/progress.md`
- گیت کیفیت STT هنوز اجرای واقعی نشده: نمونه‌ها در `data/stt-samples/` + اجرای benchmark لازم است.
