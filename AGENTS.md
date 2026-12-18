# AGENTS.md — AgentTg

دستیار هوشمند تلگرام: PTB (polling) + LangGraph `create_agent` + SQLite persistence + سرویس صوتی Cilla (HTTP) + Mini App. پروژهٔ تک‌پکیج Python با layout `src/`.

## Commands

```powershell
# نصب (venv را ترجیحاً خارج از Documents بسازید — OneDrive/AV فایل‌های اجرایی را قفل می‌کند)
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"
uv sync
npm ci                      # فقط برای sandbox ابزار run_python (Pyodide روی Node)

# تست کامل (همیشه با uv run — نه shim خام، نه base python + PYTHONPATH)
uv run python -m pytest tests/ -q

# lint — ruff.exe داخل پروژه گاهی قفل است؛ کپی در Temp اجرا شود
& "$env:LOCALAPPDATA\Temp\opencode\ruff-x.exe" check .

# اجرای ربات
uv run python -m agenttg.main          # AGENTTG_CONFIG=config.yaml + envها (BOT_TOKEN و…)

# سرور telegram-actions (MCP) — stdio پیش‌فرض، http با TG_ACTIONS_TRANSPORT=http
uv run python -m agenttg.telegram_actions.server

# بکاپ کامل (همهٔ DBها + voice-assets + نگهداری ۷ نسخه)
uv run python scripts/backup.py

# گیت کیفیت STT (وزن‌ها و سرویس Cilla لازم)
uv run python scripts/benchmark_stt.py --samples data/stt-samples --engines cilla fw
```

## Architecture

- `config.py` — Settings تایپ‌شده از YAML یک‌فایلی + `${ENV_VAR}` (الزامی) و متغیرهای اختیاری در `OPTIONAL_ENV_VARS` (نبودن → None). فیلدهای مهم: `models.onexai_base_url`، `models.vision_model`، `models.image_model/image_base_url/image_api_key_env/image_edit_style`، `models.pricing/pricing_currency`، `bot.stream_draft`، `telegram_actions.rate_limit_per_minute`، `webapp.dev_tunnel` (فعلاً بی‌استفاده). `.env` فقط در `main.load_env_file` خوانده می‌شود.
- `models_registry.py` — ساخت مدل با `init_chat_model` + پیشوندهای `1xai:` (base=onexai_base_url، key=`ONEXAI_API_KEY`، OpenAI-compatible)، `openai-compatible:`، `numes:`؛ `max_retries=2` بومی provider (بدون RunnableRetry که `bind_tools` را می‌شکند) + `with_fallbacks` + `build_model_for_spec`. مدل اصلی اقتصادی `1xai:gpt-4o-mini`، utility ارزان `1xai:qwen3.7-flash`.
- `agent.py` — `build_graph(settings, checkpointer, store, *, model, utility_model, summarize_messages, keep_messages)`: create_agent + `SummarizationMiddleware` + `MemoryInjectionMiddleware` (پرسونا/زبان per-user از context) + ابزارهای MCP. `Deps` دیتاکلاس مرکزی: user_state، resources، chat_locks (lock_for)، rate_limiter، cost_limiter، credits، settings_store، voice_assets، usage_store، **vision_graph** (وقتی `vision_model` با main متفاوت است)، journal. `thread_id_for(chat_id)` + `current_thread(deps, chat_id)` (پسوند /new).
- `memory.py` — `MemoryStore` روی BaseStore (namespace=("memories", user_id))؛ remember→key (uuid)، list (تازه‌ترین اول، timestamp اکیداً افزایشی برای ویندوز)، forget_by_id/forget، injection_text با بودجهٔ ۳۰۰/fact و ۲۰۰۰ جمع.
- `tools/` — datetime شمسی (اعداد فارسی)، web_search (Tavily→DDG، timeout، clamp)، fetch_url (ضد SSRF: اعتبارسنجی IP در هر ریدایرکت + سقف بایت)، memory_tools (ToolRuntime)، reminder_tools، document_tools، `youtube.py` (`summarize_youtube` با youtube-transcript-api + مدل utility)، `python_sandbox.py` (`run_python` در Pyodide/WASM روی Node؛ اعتبارسنجی AST با whitelist ماژول‌های امن + hook محدودکنندهٔ import در runner + env/cwd تمیز + timeout)، `image_tools.py` (`generate_image` برای agent با کسر/بازگشت اعتبار).
- `streaming.py` — ResponseStreamer: در چت خصوصی با `bot.stream_draft` از `sendMessageDraft` استفاده می‌کند (بدون دکمهٔ inline؛ توقف با `/stop`) و در خطا/گروه به edit-in-place با throttle ۲s و دکمهٔ ⛔ برمی‌گردد؛ chunk بر اساس **UTF-16**؛ `_retrying` برای send/edit (RetryAfter).
- `telegram/app.py` — wiring (TypeHandler auth در group=-1، هندلرها، callback router، post_init ژورنال+approvals+set_my_commands+menu button). دستورها: start، new، youtube (همچنین /yt)، summary (فقط ادمین همان گروه یا مالک)، stop، memory، voice، buy، balance، terms، privacy، alias، help + ادمین: model/status/audit. `_safe_edit` خطاهای «not modified» و «message not found/deleted» را no-op می‌کند.
- `telegram/handlers.py` — منطق خالص: `on_text` با فیلتر `langgraph_node=="model"`، lock، stop، دکمهٔ توقف، `UsageCallback` روی config، context شامل bot/credits/زبان/پرسونا، و مسیر جدا برای محتوای چندرسانه‌ای (`vision_graph`). `summary_handlers.py` (`/summary` روی ژورنال با مدل utility + fallback فارسی). `youtube_handlers.py` (UX یوتیوب: `/youtube`/`/yt`، تشخیص خودکار لینک در چت خصوصی با کارت دعوت، خلاصهٔ کوتاه/کامل/استاندارد/با زمان با کش، ویرایش درجا، دکمه‌های باز کردن ویدیو/لینک دیگر/بازگشت/تلاش مجدد، مدل اصلی برای سرعت).
- `telegram/voice_handlers.py` ویس→رونویسی نمایش‌داده‌شده→agent→TTS؛ `image_handlers.py` استودیو تصویر با کارت پیشرفت و اعتبار؛ `economy_handlers.py` Stars.
- `telegram_actions/` — FastMCP `server.py` با **۳۹ ابزار** (پیام/مدیا/آلبوم/ری‌اکشن/نظرسنجی/خواندن/مدیریت چت/پروفایل ربات + resolve_recipient): safety سه‌سطحی، approvals کراس‌پروسس SQLite، audit، ژورنال گروه (متن + رسانه kind/meta)، `aliases.py`، `formatting.py` (split UTF-16 + HTML)، `idempotency.py`، `dry_run`، rate-limit per tool. DB: `actions.db`. خواندن/ارسال به چت دیگر محدود/تأیید؛ در agent همهٔ ابزارها برای غیرمالک مسدود (`ToolAccessMiddleware`).
- `mcp_client.py` + `agent.py` — `load_mcp_tools` با ایزولاسیون خطای per-server، سقف ۴۰ ابزار/سرور، timeout ۳۰s و سقف ۸۰۰۰ کاراکتر نتیجه؛ سرور `telegram-mcp` (اکانت شخصی) فقط ۱۱ ابزار خواندنی با پیشوند `personal_` (لاگین هنوز انجام نشده)؛ `ToolAccessMiddleware` ابزارهای `personal_*` و `telegram-actions` را برای غیرمالک مسدود می‌کند.
- `economy.py` + `telegram/economy_handlers.py` — اعتبار با Telegram Stars (`/buy`، `/balance`، pre-checkout، successful_payment)؛ هزینهٔ تصویر/صدا/رونویسی ۱ اعتبار؛ ۳ اعتبار هدیه؛ DB: `credits.db`.
- `usage.py` — `UsageStore` (`usage.db`) + `estimate_cost` (تومان/دلار از `models.pricing` و `pricing_currency`؛ مدل‌های free صفر) + `UsageCallback` که با `record_sync` (thread-safe، چون callback در thread بدون event loop اجرا می‌شود) ثبت می‌کند؛ خلاصهٔ ۷ روزه در داشبورد.
- `user_settings.py` — تنظیمات per-user ماندگار (`voice_mode`، TTS، `language`، `persona_name`، `persona_tone`) در `user_settings.db` با migration مقاوم به race.
- `voice/assets.py` — دارایی صوتی per-user در `voice-assets/` + `voice_assets.db`؛ پخش با URL امضاشدهٔ کوتاه‌عمر از `/api/webapp/voice/<id>`.
- `images/client.py` — تولید با `/images/generations` و ویرایش با `/images/edits` (multipart استاندارد) روی 1xai؛ تشخیص MIME از magic bytes (JPEG/PNG/WebP/GIF)؛ پشتیبانی legacy با `image_edit_style: references`؛ پرامپت با `prompt_engineering.py` تقویت می‌شود.
- `backup.py` + `scripts/backup.py` — بکاپ SQLite همگام (`backup_db`) از همهٔ DBها شامل `usage.db` و `voice_assets.db` + کپی `voice-assets/`، retention ۷ نسخه با حذف پوشه‌های تودرتو.
- `main.py` — logging چرخشی در `logs/agenttg.log`؛ retention در startup؛ `build_deps` (checkpointer/store SQLite، vision_graph در صورت نیاز، همهٔ استورها)؛ `_ensure_proxy_env`؛ polling (webhook هنوز پیاده نشده).
- `webapp/` — `security.py` (HMAC initData + auth_date)، `api.py` (FastAPI: home/settings/memories/tts/voice-history/dashboard/admin شامل status/logs/restart/backup/credits؛ usage با currency)، `static/` (vanilla JS، RTL، Vazirmatn، theme تلگرام، پنل ادمین + کارت مصرف ۷ روزه). header: `X-Telegram-Init-Data`.
- `reminders.py` — `ReminderStore` (`reminders.db`) + scheduler؛ `briefing.py` — briefing روزانه ۹:۰۰ تهران؛ `telegram/inline_handlers.py` — Inline Mode.
- `scripts/watchdog.ps1` — هر ۶۰ ثانیه AgentTg/Cilla/Cloudflare + heartbeat + control.request؛ `scripts/agenttg.ps1`/`AgentTg-Control.bat`; `Dockerfile`/`docker-compose.yml`/`Caddyfile` اضافه شده‌اند ولی build واقعی نشده‌اند.
- `docs/` — extract/store اسناد (TXT/PDF/DOCX + جستجو با صفحه)؛ `docs/QA_AUDIT.md`، `SECURITY.md`، `TELEGRAM_MCP.md`، `WINDOWS_TROUBLESHOOTING.md`.

## Critical constraints

- رشته‌های فارسی: ZWNJ (U+200C) و اعداد فارسی در UI حفظ شود؛ **هرگز متن فارسی را با PowerShell (Set-Content/Get-Content) بازنویسی نکنید** — encoding خراب می‌شود. فقط ابزار write/edit.
- Cilla فقط HTTP (`/api/stt`، `/api/tts/stream`)؛ نرمال‌سازش لاتین را حذف می‌کند → `spoken.prepare_spoken_text` قبل از TTS (کوتاه ≤۶۰۰ کاراکتر، مرز جمله). وزن‌های Cilla لایسنس CC BY-NC دارند.
- خطا به کاربر: همیشه فارسی انسانی، بدون stack trace؛ سرویس صوتی down ≠ توقف مسیر متنی.
- پیام >۴۰۹۶: chunk در streaming.py. callback_data ≤۶۴ بایت (برای حافظه از key استفاده می‌شود، نه متن).
- خلاصه‌سازی تاریخچه: خروجی `SummarizationMiddleware.before_model` نباید به استریم کاربر برسد (فیلتر langgraph_node).
- `asyncio.Lock` per chat برای graph (checkpoint مشترک). stop در user_state؛ `/stop` برای حالت draft.
- `/summary` فقط ادمین همان گروه یا مالک ربات؛ ژورنال فقط پیام‌های بعد از فعال‌شدن ربات را دارد.
- تست‌ها آفلاین: ScriptedChatModel (tests/test_agent_core.py)، FakeBot، respx، fastmcp.Client in-memory، TestClient؛ تست واقعی Pyodide در صورت نبود Node/بسته skip می‌شود. ruff: E501 و B008(فقط webapp/api.py) نادیده گرفته می‌شود.
- قیمت‌های `models.pricing` snapshot تومانی/دلاری دستی هستند؛ با تغییر نرخ provider باید به‌روز شوند.
- `.env` و `config.yaml` هرگز commit نشوند؛ نوبت/تغییرات provider و کلیدها فقط در `.env`.

## Spec / Plans / Ledger

- Spec: `docs/superpowers/specs/2026-11-26-agenttg-design.md` (v1.1)
- Plans: `docs/superpowers/plans/` (A هسته ✅ · B صوت ✅ · C MCP ✅ · D MiniApp ✅)
- Ledger: `.superpowers/sdd/2026-11-26-agenttg-phase-a-core/progress.md`
- موارد باقی‌ماندهٔ کلان: PostgreSQL، webhook، تست واقعی Docker/Caddy/Cilla، بنچمارک STT، لاگین `telegram-mcp`، لایسنس تجاری Cilla، پرداخت واقعی Stars و بازبینی حقوقی.
