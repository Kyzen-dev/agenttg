# Execution Ledger — Admin & Growth Panel

Plan: `docs/superpowers/plans/2026-12-29-admin-growth-panel.md`
Spec: `docs/superpowers/specs/2026-12-29-admin-growth-panel-design.md`
Branch: `feature/agenttg-v1`

## Task status

- [x] 1. Roles, config, known_users metadata
- [x] 2. SupportStore
- [x] 3. GrowthStore
- [x] 4. Admin analytics service + payment/economy reporting
- [x] 5. Promo integration in payments + Telegram flows
- [x] 6. Support handlers + admin panel + system controls
- [x] 7. Copy, backup, erase, GTM doc
- [x] Final full pytest + ruff + commit/push

## Deviations / rulings

- Task 6: `support_prompt` به‌صورت async پیاده شد تا با سایر هندلرهای پشتیبانی هم‌خوان باشد و تست‌ها هم `await` کنند.
- Task 7: تست‌های کپی/بکاپ/حذف تیکت به `tests/test_backup.py`، `tests/test_account_and_growth.py`، `tests/test_economy.py` و `tests/test_support_flow.py` اضافه شدند؛ سند `docs/GO_TO_MARKET.md` با ساختار RTL نوشته شد.
- Verification (Task 6/7): full `pytest tests/ -q` → 538 passed، `ruff-x check .` → All checks passed، `git diff --check` پاک.

## پاس دوم ممیزی پایداری (۲۰۲۶-۱۲-۲۹)

- سند درخت تصمیم: `docs/RELIABILITY_AUDIT_2026-12.md`
- پوشش: اقتصاد/رشد (ایندکس یکتای per-user، `start_user` اتمیک، هدیهٔ سه‌فازی، تأیید دیرهنگام تخفیف)، پرداخت‌ها (مبلغ یکتا در تراکنش، ترمیم `settle_order`، محافظت paid/canceled، raceهای callback/رد ادمین، claim/release پیامک و رمزارز، صفحه‌بندی TronGrid، parse تدافعی درگاه/TronGrid، IMAP)، پایداری (timeout=10 سراسری، prune دوره‌ای، مدیریت Forbidden/RetryAfter، `_post_init` مقاوم، خاموشی تمیز، مسیر مطلق)، بکاپ (integrity_check، کپی images، نام بدون تصادم، پاک‌سازی ناقص)، ورودی/UI (callback و اعداد بلند امن، fallback متن ساده در chunkهای استریم، ارقام فارسی rate limit، پاسخ خالی مدل)، اعتبارسنجی کران‌های config.
- تست‌های regression: `tests/test_hardening_audit.py` (۳۴ تست)، `tests/test_webapp_admin.py`، `tests/test_streaming.py`.
- Verification: `ruff-x check .` → All checks passed؛ targeted → 62 passed؛ full `pytest tests/ -q` → 577 passed.
- موارد نیازمند اعتبارنامهٔ واقعی: IMAP بانک، درگاه زرین‌پال/زیبال، TronGrid، Stars، بکاپ/بازیابی تولید، watchdog سرور Altare.

## پاس سوم ممیزی پایداری (۲۰۲۶-۱۲-۲۹)

- رفع شکاف‌های باقی‌مانده: قفل `canceled` در `set_status`، رد callback با `Authority` نامعتبر/ناهمخوان، TTL مستقل رمزارز، انقضای رزرو هدیه + بازیابی `has_grant`، سقف `max_uses` در تأیید دیرهنگام، ترتیب ثبت/ارسال پاسخ پشتیبانی + rollback کامل، پاک‌سازی streamer/`busy` و rollback مدل، maintenance فوری/مستقل، pacing پیام همگانی.
- تست‌های regression جدید در `tests/test_hardening_audit.py`، `tests/test_support_flow.py`، `tests/test_telegram_handlers.py`.
- Verification: `ruff-x check .` → All checks passed؛ full `pytest tests/ -q` → 588 passed.
