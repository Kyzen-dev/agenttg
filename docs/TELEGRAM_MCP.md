# اتصال Telegram-MCP (اکانت شخصی) — فقط مالک

**وضعیت:** نصب و به AgentTg وصل شده، اما تا تکمیل `API_ID/API_HASH` و لاگین، ابزارها خطای احراز هویت می‌دهند.

## این چیست؟

[Telegram-mcp](https://github.com/KiaroSama/Telegram-mcp) یک سرور MCP بومی (Rust) است که با **اکانت شخصی تلگرام** (MTProto) کار می‌کند، نه Bot API. ۳۹۲ ابزار دارد؛ AgentTg فقط ۱۲ ابزار امن را از آن استفاده می‌کند.

- نسخه: `3.6.2`
- مسیر نصب: `C:\Users\g\Tools\Telegram-mcp`
- فایل اجرایی: `bin\telegram-mcp.exe`
- checksum SHA-256 دانلود تأیید شد.
- لایسنس: **GPL-3.0-or-later** (پروسهٔ جدا اجرا می‌شود؛ کد آن داخل ریپوی AgentTg کپی نشده است).

> ⚠️ **ریسک‌ها:** این ابزار با اکانت شخصی شما عمل می‌کند. فایل‌های session مثل رمز عبور هستند. خودکارسازی اکانت شخصی ممکن است خلاف سیاست‌های تلگرام باشد و ریسک محدودشدن اکانت دارد. برای محصول تجاری، آن را پیش‌فرض خاموش نگه دارید یا فقط برای مالک فعال کنید.

## امنیت پیاده‌سازی‌شده

1. **فقط مالک:** `ToolAccessMiddleware` هر ابزار با metadata سرور `telegram-mcp` یا `telegram-actions` را برای کاربران غیرمالک مسدود می‌کند و پیام فارسی برمی‌گرداند.
2. **فضای نام جدا:** همهٔ ابزارها با پیشوند `personal_` بارگذاری می‌شوند تا با ابزارهای `telegram-actions` قاطی نشوند.
3. **سطح حداقلی (فقط خواندن):** دقیقاً ۱۰ ابزار:
   `personal_get_chats`, `personal_get_chat`, `personal_get_full_chat`, `personal_get_full_user`, `personal_get_history`, `personal_get_messages`, `personal_get_pinned_messages`, `personal_get_message_context`, `personal_search_messages`, `personal_search_global`
4. ابزارهای نوشتن (`send_message`/`reply_to_message`) عمداً حذف شده‌اند: مالک + prompt injection نباید بتواند به‌جای او پیام بفرستد. ابزارهای حذف/ادمین/secret-chat هم هرگز بارگذاری نمی‌شوند.

## راه‌اندازی (یک‌بار)

### ۱) ساخت اپ در تلگرام

به [my.telegram.org/apps](https://my.telegram.org/apps) برو و `api_id` و `api_hash` بگیر.

### ۲) پر کردن فایل خصوصی

فایل `C:\Users\g\Tools\Telegram-mcp\.env` را باز کن و مقدارها را بگذار:

```dotenv
TELEGRAM_API_ID=123456
TELEGRAM_API_HASH=abcdef...
```

### ۳) لاگین تعاملی

در یک ترمینال معمولی (نه ابزار خودکار) اجرا کن و شماره/کد/رمز دوم را وارد کن:

```powershell
C:\Users\g\Tools\Telegram-mcp\bin\telegram-mcp.exe --config C:\Users\g\Tools\Telegram-mcp\.env login --account default
```

### ۴) بررسی

```powershell
C:\Users\g\Tools\Telegram-mcp\bin\telegram-mcp.exe --config C:\Users\g\Tools\Telegram-mcp\.env accounts --json
```

### ۵) ری‌استارت ربات

بعد از لاگین، ربات را ری‌استارت کن تا ابزارها با session فعال بالا بیایند.

## محدود کردن چت‌ها (پیشنهادی)

در `.env` شناسهٔ چت‌های مجاز را بگذار تا ابزارهای اکانت شخصی فقط همان‌ها را ببینند:

```dotenv
TELEGRAM_ALLOWED_CHAT_IDS=766810509
```

## خاموش کردن کامل

در `config.yaml` بلوک `telegram-mcp` را حذف یا کامنت کن و ربات را ری‌استارت کن. هیچ تغییری در دیتابیس AgentTg لازم نیست.

## عیب‌یابی

| نشانه | علت | راه‌حل |
|---|---|---|
| `not authorized` در ابزارها | لاگین انجام نشده | مرحلهٔ ۳ |
| ابزارها بارگذاری نمی‌شوند | مسیر exe یا `.env` غلط | مسیرها را در `config.yaml` چک کن |
| `personal_*` برای کاربر عادی خطا می‌دهد | رفتار درست | فقط مالک دسترسی دارد |
| session گم شد | پاک‌شدن `.state` | دوباره login کن |
