# وضعیت امنیت و پایداری — پیش از انتشار

**تاریخ:** ۲۰۲۶-۱۲-۱۰ · **مبنا:** ممیزی امنیتی و مهندسی همین روز + ۲۳۹ تست سبز.

## بسته‌شده در این دور

| مورد | شدت | اقدام |
|---|---|---|
| جعل `requester_id`/`requester_chat_id` در telegram-actions | P0 | همهٔ ابزارهای `telegram-actions` در agent فقط برای مالک مجاز شدند (`ToolAccessMiddleware`) |
| نوشتن روی اکانت شخصی بدون تأیید | P0 | `send_message`/`reply_to_message` از سطح `telegram-mcp` حذف شد؛ فقط ۱۱ ابزار خواندنی |
| نبود سهمیهٔ تصویر/صدا/سند | P0 | `image_enabled` واقعاً enforce شد + `cost_limiter` (۲/دقیقه، ۱۰/ساعت، ۳۰/روز) + سقف ۲۰MB سند + نام فایل sanitize |
| ۳ تست شکسته (`effective_message`) | P0 | fallback به `update.message` + تست‌ها سبز (۲۲۵) |
| `initData` قابل replay تا ۲۴ ساعت | P1 | عمر به ۱ ساعت کاهش یافت؛ خطاهای parse/auth_date/user به ۴۰۱ نگاشت شدند |
| نبود هدر امنیتی / openapi عمومی | P1 | CSP، nosniff، Referrer-Policy، Permissions-Policy، `openapi_url=None` |
| `Message is not modified` و HTML نامعتبر | P1 | idempotent شدن finish + fallback به متن ساده + متن خالی امن |
| حلقهٔ یادآور با یک خطای DB می‌مرد | P1 | try/except + backoff در حلقه |
| تکرار یادآور روزانه پس از downtime | P1 | `max(now, next_run) + delta` |
| SQLite بدون WAL/busy_timeout | P1 | WAL + busy_timeout=10000 در reminders/documents/actions |
| تاریخچهٔ صوتی سراسری در Mini App | P1 | UI حذف شد؛ endpoint فقط برای مالک؛ `/history` ربات فقط مالک |
| نبود health check | P1 | `/healthz` اضافه شد |
| نبود CI | P1 | `.github/workflows/ci.yml` (pytest + ruff) |
| تاریخچهٔ صوتی per-user | P1 | `voice_assets.db` + URL امضاشدهٔ ۱۰ دقیقه‌ای؛ هر کاربر فقط فایل خودش |
| نبود مسیر درآمد | تجاری | Telegram Stars + اعتبار + `/buy` / `/balance` + مصرف تصویر/صدا |
| تنظیمات ازدست‌رفته | P1 | `user_settings.db` + API ماندگار |
| نبود لاگ/بکاپ | P1 | Rotating log + `scripts/backup.py` + retention |
| نام مخاطب به‌جای آیدی | UX | `/alias` + resolve از alias/ژورنال + `personal_search_contacts` |

## باقی‌مانده (قبل از فروش)

1. **Identity محکم‌تر:** گیت مالک جلوی سوءاستفادهٔ کاربر عادی را می‌گیرد، اما مدل در دسترس مالک می‌تواند با prompt injection درخواست cross-chat بسازد. راه‌حل نهایی: توکن امضاشده per-turn یا اجرای in-process با `ToolRuntime`.
2. **`public: true`:** برای فروش، یا `public: false` کنید یا ثبت‌نام/سهمیهٔ اجباری بگذارید. الان سهمیهٔ هزینه‌ای در حافظه است و با ری‌استارت صفر می‌شود.
3. **initData → session:** replay تا ۱ ساعت باقی است؛ کوکی HttpOnly + nonce یک‌بارمصرف توصیه می‌شود.
4. **Logging/Backup:** لاگ چرخشی و بکاپ SQLite داریم؛ تست restore خودکار و alerting بیرونی هنوز ندارد.
5. **Cilla CC BY-NC** و **GPL-3.0** مربوط به telegram-mcp: بلوکر حقوقی فروش؛ مجوز تجاری/حقوقی لازم است.

## دستور اجرای تست

```powershell
$env:UV_PROJECT_ENVIRONMENT="C:\Users\g\.venvs\agenttg2"
uv run python -m pytest tests/ -q
& "$env:LOCALAPPDATA\Temp\opencode\ruff-x.exe" check .
```
