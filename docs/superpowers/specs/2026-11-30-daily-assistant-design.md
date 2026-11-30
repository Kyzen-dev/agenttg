# طراحی «دستیار روزمرهٔ حرفه‌ای» — یادآور، Briefing، Inline و پایداری

**تاریخ:** ۲۰۲۶-۱۱-۳۰ · **نسخه:** 1.0 · **وضعیت:** تأییدشده توسط مالک پروژه

## ۱. هدف و دامنه

تکمیل AgentTg از چت‌بات هوشمند به **دستیار روزمرهٔ قابل اتکا**: یادآور و تسک زمان‌بندی‌شده، Daily Briefing، استفاده در هر چت با Inline Mode، کنترل کامل از خود ربات (بدون Mini App)، و watchdog برای بالا نگه‌داشتن سرویس‌ها.

**provider پیش‌فرض:** HyperAPI (`https://api.hyperapi.cloud/v1`) با `gpt-6-luna`؛ utility: `deepseek-v4.1-flash`؛ fallbackها: `gpt-6.1-sol` و `deepseek-v4.1-flash`. اتصال تست شد.

**خارج از دامنه:** RAG اسناد، تولید تصویر/ویدیو، OAuth integrations، business automation، crypto، دامنهٔ production ثابت.

## ۲. یادآور و تسک زمان‌بندی‌شده

- مدل `Reminder`: `id`، `user_id`، `chat_id`، `text`، `next_run_at_utc`، `recurrence` (`once|daily|weekly`)، `enabled`، `created_at`.
- ایجاد از طریق tool داخل agent (`create_reminder`)؛ agent با datetime شمسی زمان را normalize می‌کند.
- اجرا با scheduler async در همان پروسهٔ ربات؛ polling هر ۳۰ ثانیه از SQLite و ارسال پیام در due time.
- once پس از ارسال غیرفعال؛ daily/weekly به نوبت بعد منتقل می‌شوند. همه پس از restart بازیابی می‌شوند.
- کنترل: `/reminders` با دکمهٔ 🗑 برای هر آیتم و `/cancel` برای لغو تولید جاری.
- تأخیرها/خطاها: ارسال با retry محدود؛ شکست ارسال audit لاگ دارد، کاربر دیگر بلاک نمی‌شود.

## ۳. Daily Briefing

- هر روز ۹:۰۰ تهران: یادآورهای امروز + خلاصهٔ تازه‌ترین اخبار AI با لینک منابع.
- `/briefing now` برای دریافت فوری؛ `/settings` برای خاموش/روشن (مقدار پیش‌فرش روشن).
- از همان web_search استفاده می‌شود؛ خطای جستجو = ارسال بخش کارها بدون خبر، نه شکست کامل.

## ۴. Inline Mode

- `InlineQueryHandler`: تایپ `@FjAgentbot سؤال` در Saved Messages یا چت دیگر.
- هر query به graph با thread مستقل inline و حافظهٔ بلندمدت همان کاربر می‌رود.
- خروجی: یک `InlineQueryResultArticle` با عنوان «پاسخ دستیار»، خلاصه و متن کامل؛ انتخاب آن همان متن را در چت ارسال می‌کند.
- فقط متن و ابزارهای وب؛ ویس inline ندارد. timeout/rate-limit و پیام خطای فارسی دارد.

## ۵. کنترل کامل از ربات (بدون Mini App)

| قابلیت | معادل ربات |
|---|---|
| داشبورد/وضعیت | `/status`، `/audit` (مالک) |
| افزودن حافظه | `/memory` → ➕ افزودن → پیام بعدی ذخیره می‌شود |
| جستجو/حذف حافظه | `/memory [متن]` + 🗑 |
| استودیوی صدا | `/tts متن` + دکمهٔ Mini/Lite و صدا |
| تنظیمات | `/settings` + `/voice` + `/model` (مالک) |
| شروع گفتگو | ارسال مستقیم پیام |

Mini App لایهٔ اختیاری زیباتر است و هیچ قابلیت ضروری فقط در آن قفل نیست.

## ۶. Watchdog و پایداری

- `watchdog.ps1`: بررسی هر ۶۰ ثانیهٔ AgentTg/Cilla/Cloudflare؛ restart خودکار در صورت down بودن.
- تغییر URL تونل → اجرای خودکار `update_miniapp_url.py` و اصلاح config و منوی تلگرام.
- `start-all.bat` watchdog را هم راه‌اندازی می‌کند.
- quick tunnel ذاتاً موقت است؛ watchdog پایداری را افزایش می‌دهد ولی دامنهٔ ثابت نیاز production است.

## ۷. تست و معیار موفقیت

1. ساخت یادآور once و daily و بازیابی پس از restart.
2. اجرای due reminder → ارسال پیام؛ recurring به نوبت بعد می‌رود.
3. `/reminders` لیست و 🗑 حذف کار می‌کند.
4. `/briefing now` شامل کارها و اخبار با منبع است؛ خطای جستجو = فقط کارها.
5. Inline query از نوع متنی → کارت پاسخ معتبر و ارسال در چت.
6. `/memory` افزودن/جستجو/حذف و `/tts` بدون Mini App کار می‌کند.
7. خاموشی دستی Cloudflare → watchdog آن را بالا می‌آورد و URL منوی تلگرام اصلاح می‌شود.
8. تمام تست‌های قبلی + تست‌های جدید سبز؛ ruff سبز.

## ۸. فایل‌های مورد انتظار

- `src/agenttg/reminders.py` — مدل، store و scheduler.
- `src/agenttg/briefing.py` — ساخت متن Briefing و ارسال روزانه.
- `src/agenttg/telegram/reminder_handlers.py`, `inline_handlers.py`.
- `src/agenttg/tools/reminder_tools.py`.
- `scripts/watchdog.ps1` + تغییر `start-all.bat`.
- تست‌های مربوط در `tests/test_reminders.py`, `test_briefing.py`, `test_inline.py`, `test_bot_control.py`.
