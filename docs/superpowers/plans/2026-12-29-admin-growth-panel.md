<div dir="rtl">

# برنامهٔ پیاده‌سازی پنل مدیریت، پشتیبانی و رشد فروش AgentTg

**مرجع:** `docs/superpowers/specs/2026-12-29-admin-growth-panel-design.md` (نسخهٔ 1.0)
**شاخه:** `feature/agenttg-v1`

## اصول اجرا

- هر تسک با آزمون قرمز (RED) شروع می‌شود، سپس پیاده‌سازی حداقلی تا سبز (GREEN) و در صورت نیاز بازآرایی.
- تست‌ها آفلاین با `tmp_path`، `FakeBot` و `make_deps` هستند؛ هیچ تماس شبکه‌ای واقعی ندارند.
- متن‌های فارسی فقط با ابزارهای write/edit ویرایش می‌شوند (نه PowerShell).
- `callback_data` حداکثر ۶۴ بایت و پیام‌ها حداکثر ۴۰۹۶ کاراکتر می‌مانند.
- سازگاری عقب‌رو: نبود `deps.support`/`deps.growth` رفتار قدیمی را حفظ می‌کند.

## تسک‌ها

### ۱) نقش‌ها، تنظیمات و شناخت کاربران

- فایل‌ها: `src/agenttg/config.py`، `config.example.yaml`، `deploy/altare/config.yaml`، `src/agenttg/telegram/auth.py`، `src/agenttg/user_settings.py`، `src/agenttg/agent.py`، `src/agenttg/main.py`
- تغییرات:
  - `BotSettings.support_ids: list[int] = []` و `support_ids: []` در دو YAML.
  - `is_support`، `is_staff`، پذیرش پشتیبان در `is_allowed` و `AuthMiddleware` (عدم بلاک کارکنان، ارسال username/full_name با سازگاری تک‌آرگومانی).
  - مهاجرت `known_users` با ستون‌های `username`/`full_name`، `touch_user(user_id, username=None, full_name=None)`، `get_known_user`، `search_users`، `recent_users`، `list_known_user_records`، `count_blocked`.
  - `Deps.support`/`Deps.growth` و ساخت/راه‌اندازی `SupportStore`/`GrowthStore` در `build_deps`.
- تست‌ها: `tests/test_support_roles.py` (نقش‌ها، middleware، مهاجرت و جست‌وجو).

### ۲) استور تیکت پشتیبانی

- فایل: `src/agenttg/support.py` (`SupportStore` روی `support.db`، WAL/busy_timeout)
- متدها: `setup`، `get_ticket`، `get_active_ticket`، `create_ticket`، `append_user_message`، `add_staff_message`، `list_messages`، `list_tickets`، `counts`، `set_status`، `find_ticket_for_bot_message`، `delete_user`، `list_for_user`، `count_for_user`.
- تست‌ها: `tests/test_support_store.py` (چرخهٔ وضعیت، اولویت لیست، ریپلای، حذف کاربر).

### ۳) استور رشد و کدها

- فایل: `src/agenttg/growth.py` (`GrowthStore` روی `growth.db`)
- موارد: اعتبارسنجی کد، `create_code`، `get_code`، `list_codes`، `set_active`، `count_active_codes`، `check_discount`، `reserve_discount`، `confirm_redemption`، `release_redemption`، `release_expired_reservations`، `redeem_gift`، `discount_amounts`، `record_broadcast`، `list_broadcasts`.
- تست‌ها: `tests/test_growth_store.py` (اعتبارسنجی، درصد/مبلغ، رزرو اتمیک، سقف، انقضا، هدیهٔ idempotent و جبران خطا).

### ۴) گزارش‌ها و تحلیل مدیریت

- فایل‌ها: `src/agenttg/admin_service.py`، متدهای کمکی در `economy.py`، `payments.py` (`revenue_stats`، `search`، `paid_user_ids`، `paid_breakdown`، `meta`/`order_id` در `create_order`).
- موارد: `dashboard_data`، `funnel_data`، `segment_user_ids`، `search_users`، `user_profile`.
- تست‌ها: `tests/test_admin_service.py` (KPI، قیف، سگمنت‌ها، جست‌وجو/پروفایل، درآمد تومان/USDT/Stars).

### ۵) پرداخت جایگزین + تخفیف + تبلیغات Telegram

- فایل‌ها: `src/agenttg/payments.py`، `src/agenttg/telegram/payment_handlers.py`، `src/agenttg/telegram/promo_handlers.py`، `src/agenttg/telegram/app.py`، `src/agenttg/telegram/economy_handlers.py`.
- موارد:
  - `settle_order(..., growth=None)` و `verify_online_order`/SMS/کریپتو/تأیید دستی با تأیید کد.
  - آزادسازی رزرو در لغو/خطا/رد/انقضا (`payments_loop`).
  - دکمهٔ کد تخفیف/حذف کد در `methods_keyboard` و `on_payment_pick(deps, package, uid=None)` فقط با وجود `deps.growth`.
  - اعمال قیمت نهایی در کارت/درگاه/USDT، حفظ Stars، ذخیرهٔ `meta`.
  - ویزارد ادمین `admin:promo:*`، `/redeem`، `pay:promo:*`.
  - دسترسی خواندنی پشتیبان به `pay:admin_list` و رد `pay:admin_ok/no`.
  - برچسب `gift:` در اقتصاد.
- تست‌ها: `tests/test_promo_flow.py` و افزوده‌های `tests/test_payments.py`.

### ۶) هندلرهای تلگرام: پشتیبانی، پنل و کنترل سیستم

- فایل‌ها: `src/agenttg/telegram/support_handlers.py`، `src/agenttg/telegram/admin_handlers.py`، `src/agenttg/telegram/app.py`.
- موارد:
  - `/support` + حالت انتظار + ریپلای روی پیام پشتیبانی + اطلاع‌رسانی مقاوم به کارکنان + پاسخ/بستن/بازکردن + audit + `/cancel`.
  - `admin:panel` داشبورد و کیبورد نقش‌محور؛ کاربران/جست‌وجو/پروفایل/اقدامات؛ سفارش‌ها با فیلتر و خلاصهٔ درآمد؛ قیف؛ پیام همگانی سگمنت‌دار با پیش‌نمایش/تأیید/تاریخچه؛ کنترل سیستم (وضعیت، لاگ، بکاپ، ری‌استارت watchdog، مدل).
  - `admin:*` در سمت سرور نقش‌محور؛ پیام حساس «⛔ این عملیات فقط برای مالک ربات است.».
  - دستورها: ۳۱ پایه، ۳۶ ادمین، ۳۲ پشتیبان؛ `/redeem`؛ ثبت scope برای پشتیبان‌ها.
- تست‌ها: `tests/test_admin_panel.py` و `tests/test_support_flow.py`.

### ۷) کپی محصول، حقوقی، بکاپ و پاک‌سازی

- فایل‌ها: `src/agenttg/telegram/handlers.py`، `app.py`، `account_handlers.py`، `backup.py`، `docs/GO_TO_MARKET.md`.
- موارد: به‌روزرسانی `START_TEXT`/`HELP_TEXT`/`TERMS_TEXT`/`PRIVACY_TEXT`/`on_buy`/`_cmd_invite`/`DELETE_PROMPT_TEXT`؛ افزودن `payments.db`/`support.db`/`growth.db` به بکاپ؛ حذف تیکت‌ها در `erase_user_data` (+ خروجی)؛ سند کامل بازاریابی.
- تست‌ها: `tests/test_backup.py`، `tests/test_account_and_growth.py`، `tests/test_support_flow.py`.

## راستی‌آزمایی نهایی

- `C:\Users\g\.venvs\agenttg313\Scripts\python.exe -m pytest tests/ -q`
- `C:\Users\g\AppData\Local\Temp\opencode\ruff-x.exe check .`
- `git diff --check`
- بازبینی دستی diff و commit/push روی `feature/agenttg-v1`.

</div>
