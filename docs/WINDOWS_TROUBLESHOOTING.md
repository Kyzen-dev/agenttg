# عیب‌یابی ویندوز — پروکسی، واتچ‌داگ، OpenCode

## ۱) تلگرام در ربات Timeout می‌دهد ولی curl با پروکسی کار می‌کند

- روی این سیستم `ProxyEnable=1` و `ProxyServer=127.0.0.1:10809` (xray) است، اما متغیر `NO_PROXY` باعث می‌شود Python پروکسی رجیستری را نادیده بگیرد و مستقیم به تلگرام (مسدود) وصل شود.
- `agenttg.main._ensure_proxy_env()` هنگام شروع، پروکسی رجیستری ویندوز را در `HTTP_PROXY`/`HTTPS_PROXY` می‌گذارد.
- اگر باز هم Telegram وصل نشد:
  1. `curl.exe -x http://127.0.0.1:10809 -I https://api.telegram.org` باید 302 بدهد.
  2. مطمئن شو xray/Windscribe روی `10809` در حال گوش‌دادن است.
  3. ربات را با `AgentTg-Control.bat restart` ری‌استارت کن.

## ۲) واتچ‌داگ جدید (بدون WMI)

- `scripts/watchdog.ps1` دیگر از `Get-CimInstance` استفاده نمی‌کند؛ چون WMI روی این سیستم کند/قطع می‌شد و باعث استارت‌های تکراری و پنجره‌های cmd می‌شد.
- معیار زنده‌بودن ربات: پورت `8766` یا تازه‌بودن `logs/bot.heartbeat` (هر ۱۵ ثانیه).
- فرزندان با `-WindowStyle Hidden` و لاگ در `logs/bot-*.log` / `logs/cilla-*.log` شروع می‌شوند.
- `main()` در صورت خطا (مثل قطعی شبکه) خودش هر ۱۰ ثانیه retry می‌کند و پروسه را نمی‌بندد.
- فقط یک نمونه واتچ‌داگ با Mutex `Global\AgentTgWatchdog` اجرا می‌شود.

## ۳) پنجره‌های `git.exe` و `mcp` در OpenCode (نه ربات)

- `git.exe`: مربوط به Snapshotهای OpenCode است (`--git-dir ~/.local/share/opencode/snapshot/...`). در `~/.config/opencode/opencode.jsonc` مقدار `"snapshots": false` گذاشته شد تا دیگر اجرا نشود (undo/revert مبتنی بر snapshot خاموش می‌شود).
- `mcp`: سرورهای محلی OpenCode با اسکریپت‌های `.cmd` (`playwright-mcp.cmd`، `mcp-remote.cmd` برای Vercel). هر دو در کانفیگ `"disabled": true` شدند. برای فعال‌سازی مجدد، مقدار `disabled` را بردار.
- پس از تغییرات، OpenCode را یک‌بار ری‌استارت کن (`opencode service restart` یا بستن/باز کردن TUI).

## ۴) خطای `Invalid credential` در OpenCode / OpenRouter

- خطای `Invalid credential` از خود OpenCode بود نه AgentTg؛ در `opencode.log`:
  `Failed to drain Session ... Invalid credential` و `401 GET https://opencode.ai/console/api/v2/config`.
- علت: توکن قدیمی/نامعتبر حساب OpenCode در `~/.local/share/opencode/auth.json` و نبود کلید OpenRouter.
- اقدامات انجام‌شده:
  - بکاپ: `opencode.jsonc.bak-20261216-144124` و `auth.json.bak-20261216-144124`.
  - ورودی کهنهٔ `opencode` و `verboo` از `auth.json` حذف شد.
  - مدل پیش‌فرض روی مدل سالم `numes2/deepseek-v4.1-flash-free` گذاشته شد.
  - ارائه‌دهنده‌های بدون اعتبار/کلید (`nafnaf`, `verboo`, `runcrate`, `hyper`) از `providers` حذف شدند.
  - MCPهای محلی `playwright` و `vercel` از `mcp.servers` حذف شدند تا پنجرهٔ cmd باز نکنند.
- **مدل‌های رایگان OpenCode الان بدون لاگین کار می‌کنند** (تست شد: `opencode run -m opencode/deepseek-v4.1-flash-free "..."` → `OK`).
- برای مدل‌های پولی OpenCode:
  1. از https://opencode.ai/auth یک API key بساز.
  2. در ترمینال `opencode auth login -p opencode` را بزن و کلید را وارد کن (یا در TUI: `/connect` → OpenCode).
- برای OpenRouter (کلیدی روی سیستم پیدا نشد):
  1. از https://openrouter.ai/keys یک کلید بساز.
  2. `opencode auth login -p openrouter` را بزن و کلید را وارد کن، یا `OPENROUTER_API_KEY` را در Environment Variables ویندوز ست کن.
  3. `/models` → `openrouter/<model-id>` (برای مدل‌های رایگان `:free`).
- نسخهٔ نصب‌شده (`1.19.6`) دستور `opencode service restart` ندارد؛ برای اعمال کامل تنظیمات در TUI فعلی، OpenCode را ببند و دوباره با `opencode` (یا `opencode -c` برای ادامهٔ نشست) باز کن.
