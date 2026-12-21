# استقرار AgentTg روی Altare — Bot Hosting (قالب Python)

## پیش‌نیاز
- حساب Altare و تیم روی پلن Always Free (در کنسول: `console.altare.gg`).
- Docker/Node لازم نیست؛ فقط یک زیپ آماده از `dist/agenttg-altare.zip`.

ساخت زیپ (در ویندوز از ریشهٔ پروژه):

```powershell
uv run python scripts/build_altare_bundle.py
```

خروجی: `dist/agenttg-altare.zip` شامل `bot.py`، `telegram_actions_server.py`،
`requirements.txt`، `config.yaml`، `.env.example`، `src/` و `presets/`.

## ۱) ساخت سرور در کنسول
1. وارد `console.altare.gg` شوید → **Apps → New app** (یا **Servers → New**) → دستهٔ **Bot Hosting** و قالب **Python**.
2. منابع پیشنهادی: **RAM 1 GB**، **CPU 50–100%**، **Disk 3–5 GB** (از استخر رایگان تیم؛ بعداً قابل تغییر است).
3. لوکیشن نزدیک به سرویس‌دهنده‌ها (مثلاً `de-fra` یا اولین لوکیشن در دسترس رایگان).
4. نسخهٔ پایتون را در صورت وجود **3.12** (حداقل 3.11) انتخاب کنید.

## ۲) آپلود کد
1. در کنسول سرور → **Files / File manager** → زیپ `agenttg-altare.zip` را در ریشهٔ سرور آپلود کنید.
2. روی زیپ **Extract** بزنید تا فایل‌ها مستقیماً در ریشه باز شوند (نه داخل پوشهٔ اضافه). زیپ را پاک کنید.
3. مطمئن شوید در ریشه این‌ها وجود دارند: `bot.py`، `requirements.txt`، `config.yaml`، `src/`.

> جایگزین برای فایل‌های زیاد: اتصال با SFTP (WinSCP/FileZilla) طبق راهنمای Altare.

## ۳) تنظیمات Startup
در **Startup** سرور:
- **Main file / Startup file:** `bot.py`
- **Python version:** 3.12 (اگر متغیر دارد)
- **Requirements file:** `requirements.txt` (اگر متغیر دارد)
- دستور استارت در صورت قابل‌ویرایش بودن: `python bot.py`

## ۴) متغیرهای محیطی (.env)
فایل `.env.example` را در همان ریشه به `.env` کپی/تغییرنام دهید و مقادیر را پر کنید:

```env
BOT_TOKEN=...
ONEXAI_API_KEY=...
HYPER_API_KEY=...
TAVILY_API_KEY=...
```

`config.yaml` سرور این متغیرها را می‌خواند و `bot.py` خودش `.env` را بارگذاری می‌کند.
هیچ‌کدام از این فایل‌ها نباید در گیت commit شوند.

## ۵) استارت و تست
1. سرور را **Start** کنید و کنسول زنده را ببینید: ابتدا نصب بسته‌ها با pip و سپس لاگ‌های ربات.
2. در تلگرام به ربات پیام بدهید. اگر خطای `ConfigError` دیدید یعنی متغیر محیطی در `.env` جا افتاده است.
3. خطاهای رایج: `ModuleNotFoundError` → بسته در `requirements.txt` نبوده؛ خطای مسیر فایل → فایل‌ها در ریشه باز نشده‌اند.

## داده‌ها، آپدیت و بکاپ
- SQLiteها در اولین اجرا در `data/` ساخته می‌شوند: `agenttg.db` (چک‌پوینت‌ها/حافظه)، `user_settings.db`، `credits.db`، `usage.db`، `voice_assets.db`، `reminders.db`، `documents.db` و پوشهٔ `voice-assets/`.
- برای انتقال دادهٔ فعلی ویندوز: ابتدا ربات را روی Altare متوقف کنید، سپس فایل‌های `data/` محلی (پس از بستن ربات محلی) را از طریق فایل‌منیجر/SFTP در `data/` سرور آپلود کنید و دوباره Start بزنید.
- قبل از هر آپدیت از سرور **Snapshot/Backup** بگیرید؛ فقط `src/` و فایل‌های کد را جایگزین کنید و `data/`، `.env` و `config.yaml` را دست نزنید؛ سپس Restart.
- اگر `requirements.txt` تغییر کرد، آن را هم آپلود کنید تا در استارت بعدی نصب شود.
- خروجی `logs/agenttg.log` روی دیسک سرور است؛ کنسول زنده هم در دسترس است.

## تفاوت‌ها با نسخهٔ ویندوز (طبق انتخاب فعلی)
- **مینی‌اپ/وب‌اپ غیرفعال است** (`webapp.enabled: false`). برای فعال‌سازی بعدی به HTTPS عمومی نیاز است (Docker Apps با `go.altare.global` یا تونل Cloudflare).
- **صدا/Cilla غیرفعال است** (`voice.mode: "off"`). سرویس Cilla روی این پلن رایگان کنار ربات جا نمی‌شود (torch + وزن‌های gated)؛ می‌توان آن را روی سرور دیگری اجرا و `cilla_base_url` را به آن اشاره داد.
- **ابزار `run_python`** به Node.js نیاز دارد که در قالب Python معمولاً نصب نیست؛ این ابزار خطا برمی‌گرداند (بقیهٔ ابزارها سالم‌اند). برای فعال‌سازی باید از مسیر Docker App یا Sandbox (نصب Node) استفاده شود.
- **ffmpeg** در قالب Python از پیش نیست؛ چون صدا خاموش است مشکلی ایجاد نمی‌کند.
- **telegram-mcp** (اکانت شخصی، مسیر ویندوزی) در `config.yaml` سرور حذف شده؛ فقط `telegram-actions` با `telegram_actions_server.py` فعال است.
