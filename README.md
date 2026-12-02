# AgentTg — دستیار هوشمند تلگرام 🤖

ربات تلگرامی مبتنی بر **LangGraph 1.x** با چت چندنوبتهٔ فارسی (streaming)، routing چندمدلی (OpenAI / Anthropic / Gemini / OpenAI-compatible)، حافظهٔ کوتاه‌مدت و بلندمدت، ابزارهای وب، **MCP** با سرور first-party اکشن‌های تلگرام، **صوت فارسی** (سرویس Cilla) و **Mini App** برای تنظیمات و داشبورد.

![Mini App](docs/assets/miniapp-preview.png)

## قابلیت‌ها

| بخش | جزئیات |
|---|---|
| 💬 چت | streaming (edit-in-place + throttle)، دکمهٔ ⛔ توقف تولید، chunk خودکار >۴۰۹۶ (UTF-16)، مدیریت ۴۲۹ |
| 🧠 حافظه | کوتاه‌مدت (checkpointer روی SQLite، تداوم پس از restart) + بلندمدت per-user با remember/forget و تزریق بودجه‌دار به system prompt |
| 🤖 مدل‌ها | ۴ provider + fallback chain + retry + تعویض زنده با `/model` + خلاصه‌سازی خودکار تاریخچه |
| 🔍 ابزارها | web_search (Tavily→DuckDuckGo)، fetch_url (ضد SSRF)، datetime شمسی با اعداد فارسی |
| 🌐 MCP | اتصال هر سرور MCP فقط از config (`mcp_client` با ایزولاسیون خطا) + ۷ preset در `presets/` |
| ⚡ telegram-actions | سرور FastMCP با ۱۳ ابزار (پیام/ری‌اکشن/poll/جستجوی تاریخچه/آمار/pin/delete/ban/…) + مدل امنیتی سه‌سطحی + **تأیید inline برای اکشن‌های حساس** + audit log + ژورنال گروه |
| 🎙 صوت | ویس → رونویسی نمایش‌داده‌شده → پاسخ؛ سه حالت off/on/auto؛ TTS فارسی با Cilla (Lite/Mini)، خلاصهٔ گفتاری کوتاه، WAV→OGG Opus |
| 👥 گروه | فعال‌سازی با منشن/ریپلای، نام فرستنده در context، ژورنال پیام‌ها برای خلاصه‌سازی |
| 🎛 Mini App | سه صفحه: تنظیمات، حافظه (جستجو/حذف)، داشبورد مالک (وضعیت سرویس‌ها، MCP، audit) — احراز HMAC رسمی، تم بومی تلگرام، RTL + Vazirmatn |
| ⏰ یادآور | ساخت با زبان طبیعی، once/daily/weekly، `/reminders` و حذف — پایدار در SQLite پس از restart |
| 🌅 Briefing | `/briefing now` + ارسال روزانه ۹:۰۰ تهران: کارهای امروز و اخبار AI با منبع |
| 💬 Inline Mode | `@FjAgentbot سؤال` در Saved Messages یا هر چت — بدون باز کردن ربات |
| 🎛 کنترل بدون Mini App | `/memory` افزودن/جستجو/حذف، `/tts` با Mini/Lite و انتخاب صدا، `/voices` |
| 🩺 پایداری | `scripts/watchdog.ps1` برای restart خودکار AgentTg/Cilla/Cloudflare و `restart-all.bat` برای ری‌استارت دستی |
| 🕘 تاریخچه صدا | `/history` و صفحهٔ آرشیو Mini App با زمان، مدت، حجم و پخش هر فایل |
| 📚 اسناد | ارسال PDF/TXT/DOCX، `/docs` و `/forgetdoc` — سؤال از سند با نقل قول و شماره صفحه |

## راه‌اندازی سریع (ویندوز)

```powershell
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"   # جلوگیری از قفل OneDrive/AV
uv sync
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

## تست و lint

```powershell
uv run python -m pytest tests/ -q     # ۱۵۲ تست آفلاین
ruff check .
```

## معماری و اسناد

- Spec طراحی: `docs/superpowers/specs/2026-11-26-agenttg-design.md`
- پلن‌های فاز: `docs/superpowers/plans/` (A هسته ✅ · B صوت ✅ · C MCP ✅ · D Mini App ✅ · E استقرار — خارج از دامنهٔ فعلی)
- قراردادهای پروژه: `AGENTS.md`
- گیت کیفیت STT: `scripts/benchmark_stt.py` (اجرای واقعی با نمونه‌های `data/stt-samples/` در انتظار)
