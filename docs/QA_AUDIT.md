# ممیزی QA/PO — AgentTg

**به‌روزرسانی:** ۲۰۲۶-۱۲-۱۹ · **وضعیت تست:** ۳۳۹ تست خودکار سبز + `ruff check .` تمیز

## خلاصه

ربات از نظر عملکردی کامل است: چت streaming با `sendMessageDraft` + `/stop`، حافظهٔ کوتاه/بلندمدت، مدل اقتصادی `1xai:gpt-4o-mini` با Vision و utility ارزان `qwen3.7-flash`، ابزارهای Tier 2 (`run_python` سخت‌شده با Pyodide، `summarize_youtube`، `generate_image`)، ۳۹ ابزار `telegram-actions` با تأیید/audit/dry-run/idempotency، استودیو صدا و تصویر (تولید/ویرایش روی 1xai با اتصال MIME)، `/summary` گروهی محدود به ادمین/مالک، Inline Mode، یادآور، Briefing، اقتصاد Telegram Stars، پنل مدیریت Mini App با مصرف ۷ روزهٔ توکن/هزینه (تومان) و بکاپ کامل (شامل `usage.db`، `voice_assets.db` و `voice-assets/`).

## ماتریس تست دستی/زنده

| مسیر | اقدام | نتیجه | وضعیت |
|---|---|---|---|
| خوشآمد | `/start` | دکمه‌های شفاف + پنل وب | ✅ |
| چت | متن + streaming | draft بومی در چت خصوصی + fallback edit-in-place | ✅ تست زنده draft + واحد |
| توقف | `/stop` یا دکمهٔ ⛔ | توقف تولید | ✅ تست واحد |
| مدل‌ها | `1xai:gpt-4o-mini` اصلی / `qwen3.7-flash` utility | پاسخ OK، tool-calling ✅، Vision ✅ | ✅ تست زنده |
| حافظه | «یادت باشه…» + `/memory` | ذخیره/جستجو/حذف | ✅ |
| `/new` | conversation تازه | بدون مخلوط شدن history | ✅ |
| اسناد | TXT/PDF/DOCX | `/docs` + پاسخ با صفحه | ✅ |
| یادآور/Briefing | `/reminders`، `/briefing now` | ثبت/اجرا/حذف + اخبار | ✅ |
| صوت | ویس→متن و متن→صدا (Cilla) | رونویسی + TTS | ✅ تست واحد/سرویس بالا |
| تصویر | `/image`، `/studio`، ویرایش عکس | 1:1 (32s)، 9:16 (21.6s)، 16:9 (19.6s)، ویرایش JPEG تلگرام (18s) روی `gpt-image-2.6-flare` | ✅ تست زنده از کد ربات |
| ابزار agent | `generate_image` | ارسال عکس + کسر/بازگشت اعتبار | ✅ تست زنده + واحد |
| `summarize_youtube` | لینک واقعی یوتیوب | ۶ سگمنت + خلاصهٔ فارسی (10.5s) | ✅ تست زنده |
| `run_python` | math + تلاش `import os`/`import js` | مجاز/مسدود (AST + import hook + env/cwd تمیز) | ✅ تست واقعی Pyodide |
| telegram-actions (پیام/مدیا) | send_message/with_buttons/edit/react/location/contact/photo/album/file/video/audio/voice/copy | همه ارسال و پاک‌سازی موفق | ✅ تست زنده |
| telegram-actions (گروه) | `Test bo` (`-1005875035306`, ربات ادمین) | خواندن‌ها، ساخت/ابطال دعوت‌لینک، تغییر/بازگردانی عنوان، dry-run | ✅ تست زنده؛ اکشن‌های مخرب عضو تست نشد |
| telegram-actions (تأیید) | approve/deny + حذف پیام | رفع باگ پیام حذف‌شده (`_safe_edit`) | ✅ تست زنده + regression |
| Inline | `@FjAgentbot سؤال` | کارت پاسخ + جستجو/ویرایش | ✅ |
| خلاصهٔ یوتیوب | `/youtube`، تشخیص خودکار لینک، دکمه‌های کوتاه/کامل/با زمان/باز کردن/لینک دیگر/بازگشت، کش، خطا و retry | ۱۱ تست واحد + تست زندهٔ زیرنویس/خلاصه/کارت دکمه‌دار | ✅ |
| گروه | منشن/ریپلای، ژورنال، `/summary` | خلاصه با مدل utility؛ دسترسی فقط ادمین/مالک | ✅ تست مدل زنده + واحد |
| Mini App | ۴ تب + پنل مدیریت | تنظیمات زبان/پرسونا/مدل، مصرف ۷ روزه با تومان، بدون خطای صفحه | ✅ Playwright زنده |
| usage | مصرف واقعی مدل | ۱۲ توکن / ۰٫۷۶ تومان در داشبورد (رفع باگ thread callback) | ✅ تست زنده |
| بکاپ | اجرای واقعی `scripts/backup.py` | ۸ آیتم شامل usage/voice_assets | ✅ تست زنده + واحد |
| Multi-user | کاربران غیرمالک | چت/Mini App آزاد، ابزارهای حساس مخصوص مالک | ✅ |

## یافته‌ها و تصمیم‌های اخیر

| مورد | وضعیت |
|---|---|
| مدل گران `gpt-6.3-astra` | جایگزین با `gpt-4o-mini` (۵۰٬۶۹۸/۲۰۲٬۷۹۱ تومان به ازای ۱M) + utility `qwen3.7-flash` (۱۰٬۱۴۰/۴۳٬۹۳۸) |
| ویرایش عکس JPEG تلگرام | رفع باگ MIME (`image.png` ثابت → تشخیص magic bytes) و تست زنده |
| تولید تصویر روی HyperAPI قبلی | مهاجرت به 1xai (`/images/generations` + `/images/edits`)؛ حداقل ابعاد 1024 |
| ثبت usage | کال‌بک در thread بدون event loop خطا می‌داد و بی‌صدا صفر می‌شد؛ `record_sync` thread-safe + تست worker-thread |
| توقف در `sendMessageDraft` | draft کیبورد ندارد → دستور `/stop` اضافه و ثبت شد |
| امنیت `run_python` | AST + whitelist import + hook `builtins.__import__` + حذف env/پوشهٔ موقت |
| `/summary` | محدود به ادمین گروه یا مالک؛ تست واحد دسترسی + تست زندهٔ مدل |
| دکمهٔ تأیید پیام حذف‌شده | خطای `query.message None` رفع و `_safe_edit` مقاوم شد |
| بکاپ | `usage.db`، `voice_assets.db` و `voice-assets/` اضافه شدند؛ retention nested-safe |
| مدل Vision | `vision_model` اختیاری (پیش‌فرض config: `1xai:gpt-4o-mini`)؛ مسیر جدا در `on_text` |
| `summarize_youtube` / مدیای باقی‌مانده | همه زنده تست شدند (YouTube، file/video/audio/voice) |
| OpenRouter | کلید قدیمی 401 حذف شد؛ کلید جدید اختیاری |
| اکانت شخصی Telegram-MCP | `.env` بدون `TELEGRAM_API_ID/HASH`؛ لاگین تعاملی باقی مانده |
| Inline timeout / 503 / 402 provider | fallback chain + مدل سریع inline + timeout |
| لایسنس Cilla | CC BY-NC؛ قبل از فروش مجوز تجاری یا provider جایگزین لازم است |
| RAG/BM25 | جستجوی word-overlap کافی برای بتا؛ embedding در roadmap |

## موارد باقی‌مانده (خارج از تست‌های سبز)

- ⚠️ PostgreSQL (`db.postgres_dsn` هنوز بی‌استفاده)، Webhook با `secret_token` (فقط polling)، build/run واقعی Docker/Caddy/Cilla و watchdog لینوکسی.
- ⚠️ بنچمارک واقعی STT (فقط `sample-fa.wav`) و انتخاب موتور؛ لایسنس تجاری Cilla.
- ⚠️ لاگین `telegram-mcp` (نیازمند API_ID/API_HASH و ورود تعاملی) و تست ابزارهای `personal_*`.
- ⚠️ تست اکشن‌های مخرب گروهی (ban/unban/mute/permissions/photo) روی گروه تستی مجزا.
- ⚠️ تکمیل تست پرداخت واقعی Telegram Stars و بازبینی حقوقی `terms`/`privacy`؛ بکاپ offsite/رمزنگاری و تست restore.
- ⚠️ commit/push و اجرای CI روی GitHub (repo remote ندارد و `gh` نصب نیست)؛ GIF دموی README؛ به‌روزرسانی دستی قیمت‌ها.
- ⚠️ یوتیوب: برخی IPها/ویدیوها توسط YouTube بلاک می‌شوند و ارائه‌دهنده گاهی کند است؛ UX خطا/تلاش مجدد آماده است (توصیه: پروکسی/کوکی در استقرار).

## نتیجه

**آمادهٔ بررسی/استقرار آزمایشی** — منطق محصول و مسیرهای کاربری زنده تست شده‌اند؛ موارد باز عمدتاً زیرساخت تولید، حساب‌های بیرونی و الزامات حقوقی/تجاری‌اند.
