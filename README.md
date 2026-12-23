# AgentTg — دستیار هوشمند تلگرام 🤖

ربات تلگرامی مبتنی بر **LangGraph 1.x** با چت چندنوبتهٔ فارسی (streaming)، routing چندمدلی (OpenAI / Anthropic / Gemini / OpenAI-compatible)، حافظهٔ کوتاه‌مدت و بلندمدت، ابزارهای وب، **MCP** با سرور first-party اکشن‌های تلگرام (۳۹ ابزار)، **صوت فارسی** (سرویس Cilla)، **استودیوهای صدا و تصویر** و **Mini App** برای تنظیمات، داشبورد مدیریت و آرشیو صدا.

![Mini App](docs/assets/miniapp-preview.png)
![داشبورد مصرف Mini App](docs/assets/miniapp-usage.png)

## قابلیت‌ها

| بخش | جزئیات |
|---|---|
| 💬 چت | streaming (پیش‌نمایش زندهٔ `sendMessageDraft` در چت خصوصی + fallback خودکار به edit-in-place با throttle ۲s و دکمهٔ ⛔ توقف؛ دستور `/stop` برای توقف در حالت draft)، chunk خودکار >۴۰۹۶ (UTF-16)، مدیریت ۴۲۹ |
| 🧠 حافظه | کوتاه‌مدت (checkpointer روی SQLite، تداوم پس از restart) + بلندمدت per-user با remember/forget و تزریق بودجه‌دار به system prompt |
| 🤖 مدل‌ها | provider اصلی `1xai:` (OpenAI-compatible، `onexai_base_url`) با مدل اقتصادی `gpt-4o-mini`، utility ارزان `qwen3.7-flash`، fallback chain + retry + تعویض زنده با `/model` یا Mini App (مالک) + خلاصه‌سازی خودکار تاریخچه |
| 🔍 ابزارها | `web_search` (Tavily→DuckDuckGo)، `fetch_url` (ضد SSRF)، `datetime` شمسی، `run_python` (sandbox با Pyodide/WASM روی Node)، `summarize_youtube`، `generate_image` (ابزار agent) و **درک عکس (Vision)** با ارسال عکس به مدل چندرسانه‌ای |
| 🌐 MCP | اتصال هر سرور MCP فقط از config (`mcp_client` با ایزولاسیون خطا، سقف ۴۰ ابزار/سرور، timeout ۳۰s و سقف ۸۰۰۰ کاراکتر نتیجه) + ۸ preset در `presets/` |
| ⚡ telegram-actions | سرور FastMCP با ۳۹ ابزار در ۵ دامنه (پیام‌رسانی، خواندن، مدیریت چت، پروفایل بات، آلبوم/مدیا) + مدل امنیتی سه‌سطحی + تأیید inline + audit + ژورنال گروه + `dry_run` + idempotency (SQLite) + rate-limit per tool + شکستن خودکار >۴۰۹۶ و HTML |
| 🎙 صوت | ویس → رونویسی نمایش‌داده‌شده → پاسخ؛ سه حالت off/on/auto؛ TTS فارسی با Cilla (Lite/Mini)، خلاصهٔ گفتاری کوتاه، WAV→OGG Opus |
| 👥 گروه | فعال‌سازی با منشن/ریپلای، نام فرستنده در context، ژورنال پیام‌ها و رسانه‌ها، خلاصه‌سازی چت با بازهٔ زمانی (`/summary 24h|7d|6`) |
| 🎬 استودیو تصویر | `/studio` + دکمهٔ استودیو — متن→تصویر با 1xai (`/images/generations`) و ویرایش عکس با `/images/edits`؛ ژانر/نور/نسبت (1024x1024، 1024x1536، 1536x1024) و تعداد |
| ⏰ یادآور | ساخت با زبان طبیعی، once/daily/weekly، `/reminders` و حذف — پایدار در SQLite پس از restart |
| 🌅 Briefing | `/briefing now` + ارسال روزانه ۹:۰۰ تهران: کارهای امروز و اخبار AI با منبع؛ شخصی‌سازی بخش‌ها/شهر/تعداد خبر از تنظیمات؛ کاربران مسدود ارسال نمی‌گیرند |
| 💬 Inline Mode | `@FjAgentbot سؤال` در Saved Messages یا هر چت — بدون باز کردن ربات |
| ⭐ اعتبار | پرداخت با Telegram Stars (`/buy`، `/balance`)؛ هزینهٔ تصویر/صدا/رونویسی ۱ اعتبار؛ ۳ اعتبار هدیه؛ مالک معاف |
| 📇 علیاس | `/alias نام آیدی` برای ارسال پیام با نام مخاطب؛ `resolve_recipient` (alias، ژورنال، مخاطبین personal) |
| 🎛 Mini App | تب‌های دستیار/حافظه/صدا/بیشتر + پنل مدیریت؛ تنظیمات زبان پاسخ، نام و لحن دستیار، مدل (مالک)، TTS؛ آرشیو صدا با URL امضاشده؛ داشبورد ۷ روزهٔ مصرف توکن/هزینه (تومان قابل تنظیم از config) و تعداد گفتگوها |
| 🩺 پایداری | `scripts/watchdog.ps1` (بدون WMI، TCP + heartbeat)، `AgentTg-Control.bat`، بکاپ کامل SQLite (شامل `usage.db`، `voice_assets.db` و فایل‌های `voice-assets/`) با نگهداری ۷ نسخه |
| 📚 اسناد | ارسال PDF/TXT/DOCX، `/docs` و `/forgetdoc` — سؤال از سند با نقل قول و شماره صفحه |
| 📺 خلاصهٔ یوتیوب | `/youtube` (یا `/yt`) یا فرستادن لینک در چت خصوصی → کارت دعوت با دکمه، خلاصهٔ فارسی از زیرنویس با دکمه‌های **کوتاه / کامل / با زمان / باز کردن ویدیو / لینک دیگر / بازگشت**، ویرایش درجا، کش هر سبک و خطاهای فارسی با دکمهٔ تلاش مجدد |
| 🔐 حساب و داده | `/export` خروجی کامل JSON (حافظه، اسناد، یادآورها، تصاویر، صداها، بازخورد و مصرف) · `/delete` یا `/delete_me` حذف کامل و فوری حساب با تأیید دو مرحله‌ای (گفتگوها، حافظه، اسناد، تصاویر/صداها، ژورنال گروه، تنظیمات و صفر شدن اعتبار؛ ledger برای حسابداری می‌ماند) |
| 📊 پنل مدیریت | تحلیل رشد (کاربران کل/فعال ۲۴س/۷روز/جدید، اعتبار در گردش، رضایت بازخورد، مصرف و هزینه با واحد پول)، پیام همگانی برای همهٔ کاربران شناخته‌شده به‌جز مسدودها، پاک‌سازی کامل دادهٔ کاربر |
| 📜 حقوقی | `/terms` و `/privacy` (با اشاره به `/export` و `/delete`) + صفحات وب Mini App |

## راه‌اندازی سریع (ویندوز)

```powershell
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"   # جلوگیری از قفل OneDrive/AV
uv sync
npm ci                                                        # فقط برای sandbox ابزار run_python (Pyodide)
copy .env.example .env
copy config.example.yaml config.yaml    # BOT_TOKEN و admin_ids را تنظیم کنید
uv run python -m agenttg.main
```

برای اکشن‌های تلگرام، در `config.yaml` فعال کنید:
```yaml
mcp_servers:
  telegram-actions:
    command: uv
    args: ["run", "python", "-m", "agenttg.telegram_actions.server"]
```

سرویس صوتی: پروژهٔ [Cilla](https://github.com/mohammedyasinbemani-ai/cilla-persian-tts) روی `127.0.0.1:8000` اجرا شود (برای ویس و TTS). ffmpeg برای voice note لازم است.

### ابزارهای Tier 2
- **`run_python`**: کد پایتون را در Pyodide (WASM) داخل پروسهٔ Node با timeout اجرا می‌کند؛ بدون دسترسی به فایل‌سیستم/شبکهٔ میزبان. اعتبارسنجی AST + hook محدودکنندهٔ import در runner فقط ماژول‌های امن (math، json، re، datetime و…) را مجاز می‌داند. نیازمند `npm ci` و Node.js 20+.
- **`summarize_youtube`**: زیرنویس یوتیوب را می‌خواند و خلاصه می‌کند. برای UX کامل‌تر، دستور `/youtube` و جریان دکمه‌ای (`youtube_handlers.py`) با گزینه‌های کوتاه/کامل/با زمان، کش نتیجه، تشخیص خودکار لینک و دکمه‌های بازگشت/تلاش مجدد موجود است.
- **`generate_image`**: agent می‌تواند تصویر بسازد و در همان چت بفرستد (با کسر ۱ اعتبار برای کاربر غیرمالک). تولید و ویرایش تصویر روی endpoint های 1xai (`/images/generations` و `/images/edits`) با کلید `ONEXAI_API_KEY` انجام می‌شود؛ حداقل ابعاد 1024×1024 است. برای provider قدیمی، `models.image_base_url`، `models.image_api_key_env` و `models.image_edit_style: references` را تنظیم کنید.
- **`/summary`**: در گروه‌ها `/summary 24h`، `/summary 7d` یا `/summary <ساعت>` پیام‌های ژورنال‌شده را با مدل utility خلاصه می‌کند. دسترسی فقط برای **ادمین‌های همان گروه یا مالک ربات** است.
- **`vision_model`**: مدل تحلیل عکس در config (`models.vision_model`)؛ اگر `main` مدلی بدون Vision باشد، عکس‌ها با این مدل پردازش می‌شوند.
- **`/stop`**: توقف پاسخ در حال تولید (مکمل دکمهٔ ⛔ در مسیر fallback و راه‌حل نبود دکمه در حالت `sendMessageDraft`).
- **درک عکس**: عکس‌های ارسالی (غیر از حالت «ویرایش عکس») به‌صورت چندرسانه‌ای به مدل main داده می‌شوند؛ مدل main باید vision-capable باشد.

## Mini App و داشبورد
- **تنظیمات**: زبان پاسخ (`fa`/`en`)، نام و لحن دستیار (per-user)، مدل اصلی (فقط مالک)، حالت صوتی و پیش‌فرض TTS.
- **پنل مدیریت** (فقط مالک): سلامت ربات/Cilla/Watchdog/Heartbeat، مصرف ۷ روزهٔ توکن و هزینهٔ تخمینی هر مدل، تعداد گفتگوها، ری‌استارت ربات/Cilla، بکاپ، لاگ‌ها، اعتبار کاربران، MCP و audit.
- قیمت‌گذاری تخمینی با `models.pricing` در `config.yaml` قابل بازنویسی است (دلار به ازای هر ۱ میلیون توکن: `[ورودی، خروجی]`)؛ مدل‌های دارای `free` در نام، هزینهٔ صفر دارند.
- ⚠️ برای اینکه سنجش مصرف کار کند، پاسخ‌های provider باید `usage_metadata` (کلیدهای `input_tokens`/`output_tokens`) برگردانند.

## اجرا با Docker (اختیاری)

```bash
cp config.example.yaml config.yaml   # مقادیر را تنظیم کنید
cp .env.example .env
docker compose up -d --build
```

سرویس‌ها: `agent` (پورت داخلی 8766)، `cilla` (ایمیج/پوشهٔ سرویس صوتی)، `caddy` (HTTPS و reverse proxy برای Mini App/webhook). فایل‌های `config.yaml`، `data/`، `logs/` و `backups/` به‌صورت volume سوار می‌شوند و secretها فقط از `.env` می‌آیند. برای Cilla ایمیج محلی را با `CILLA_IMAGE` تنظیم کنید یا سرویس را با فایل compose خودتان جایگزین کنید.

## تست و lint

```powershell
uv run python -m pytest tests/ -q     # آفلاین؛ تست واقعی Pyodide در صورت نبود Node/بسته skip می‌شود
ruff check .
```

## معماری و اسناد

- Spec طراحی: `docs/superpowers/specs/2026-11-26-agenttg-design.md`
- پلن‌های فاز: `docs/superpowers/plans/` (A هسته ✅ · B صوت ✅ · C MCP ✅ · D Mini App ✅)
- قراردادهای پروژه: `AGENTS.md`
- گیت کیفیت STT: `scripts/benchmark_stt.py` (اجرای واقعی با نمونه‌های `data/stt-samples/` در انتظار)
- امنیت: `docs/SECURITY.md` · عیب‌یابی ویندوز/پروکسی: `docs/WINDOWS_TROUBLESHOOTING.md`

## Known limitations
- لایسنس وزن‌های Cilla (CC BY-NC 4.0) برای استفادهٔ تجاری نیازمند مجوز از oncillaai.com یا تعویض provider صوتی است.
- گیت کیفیت STT هنوز اجرای واقعی نشده و انتخاب موتور پیش‌فرض (wav2vec2 در برابر faster-whisper) معلق است.
- مهاجرت کامل به Postgres و webhook هنوز پیاده‌سازی نشده؛ `db.postgres_dsn` در config ذخیره می‌شود ولی مسیر SQLite فعال است.
- بکاپ‌ها محلی هستند (بدون offsite/رمزنگاری) و watchdog فعلی ویندوزی است؛ در Docker/Linux به‌جای آن از healthcheck و `restart: unless-stopped` استفاده می‌شود.
- قیمت‌های `models.pricing` باید با نرخ روز 1xai همگام نگه داشته شوند (به‌صورت تومان به ازای هر ۱M توکن).
- در حالت `stream_draft` (چت خصوصی) پیش‌نمایش با draft بومی است؛ دکمهٔ ⛔ توقف فقط در مسیر fallback/edit-in-place نمایش داده می‌شود و در حالت draft می‌توان با دستور `/stop` تولید را متوقف کرد.

---

## English summary

AgentTg is a Persian-first Telegram AI assistant built with LangGraph 1.x and python-telegram-bot. It provides streaming chat with long/short-term memory, multi-provider model routing with fallbacks, web search/fetch tools, a 39-tool first-party MCP server for safe Telegram actions (3-tier safety, inline approvals, audit log, dry-run, idempotency, per-tool rate limits), Persian voice (STT/TTS via Cilla), image generation/editing, document Q&A, reminders, daily briefings, inline mode, Telegram Stars credits, per-user aliases, and a Telegram Mini App with user settings and an owner admin/usage dashboard. Tier-2 agent tools include a Pyodide (WASM) Python sandbox, YouTube transcript summarization, image generation, and photo vision input.

Quick start (Windows): install dependencies with `uv sync` and `npm ci` (for the sandbox runtime), copy `.env.example` → `.env` and `config.example.yaml` → `config.yaml`, then run `uv run python -m agenttg.main`. Tests: `uv run python -m pytest tests/ -q`. Docker users can run `docker compose up -d --build` (agent + Cilla + Caddy). The Cilla voice weights are CC BY-NC 4.0 and require a commercial license or provider swap for commercial use.
