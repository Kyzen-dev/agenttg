# Daily Assistant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** یادآور پایدار، Daily Briefing، Inline Mode، کنترل کامل از ربات و watchdog برای دستیار روزمره.

**Architecture:** SQLite reminders + async scheduler در همان پروسه؛ agent tool برای ایجاد؛ PTB InlineQueryHandler و هندلرهای جدید در همان `app.py`. watchdog جدا PowerShell با restart و URL update خودکار.

**Tech Stack:** Python 3.11+, PTB ≥21, LangGraph, aiosqlite, FastAPI, PowerShell, pytest.

**Spec:** `docs/superpowers/specs/2026-11-30-daily-assistant-design.md`

## Global Constraints

- تست اول قرمز، سپس پیاده‌سازی و commit جدا برای هر تسک.
- هر منطق async آفلاین با FakeBot/FakeGraph تست شود؛ زمان را inject کن (نه sleep واقعی).
- رشته‌های فارسی و ZWNJ و اعداد فارسی حفظ شوند؛ خطاها فقط پیام انسانی فارسی.
- `/reminders` و `/briefing now` و `/tts` بدون Mini App کار کنند.
- quick tunnel فقط با watchdog و URL updater مدیریت شود، بدون فرض پایداری.
- `uv run python -m pytest tests/ -q` سبز شود.

## Review Focus

1. **Due reminder هنگام restart** — باید دوباره زمان‌بندی و ارسال شود → Task 1.
2. **تکرار daily/weekly** — نباید در همان دقیقه دوباره ارسال شود → Task 1.
3. **Inline query خالی/طولانی/خطای LLM** — نباید خطای خام یا کارت خالی تولید شود → Task 4.
4. **/memory flow با پیام عادی بعدی** — فقط کاربر همان چت/کاربر ثبت‌شده fact شود → Task 5.
5. **Watchdog وقتی Cloudflare مرده** — باید process و URL منو را اصلاح کند → Task 6.

---

### Task 1: ReminderStore و scheduler

**Files:**
- Create: `src/agenttg/reminders.py`
- Test: `tests/test_reminders.py`

**Interfaces:**
- Produces: `@dataclass Reminder(id: int, user_id: int, chat_id: int, text: str, next_run_at_utc: float, recurrence: str, enabled: bool)`؛ `class ReminderStore(db_path)` با `setup()`, `add(user_id, chat_id, text, next_run_at_utc, recurrence="once") -> int`, `due(now) -> list[Reminder]`, `mark_fired(reminder) -> None`, `list_for_user(user_id) -> list[Reminder]`, `cancel(id, user_id) -> bool`.
- `class ReminderScheduler(store, bot)` با `async tick(now) -> int` که dueها را ارسال و mark_fired می‌کند.
- Recurrence: once → enabled=False؛ daily +=86400؛ weekly +=604800. due: `enabled=1 AND next_run_at_utc <= now`.

- [ ] **Step 1: تست قرمز** — add once/daily، due زمان قبل/بعد، mark_fired روی once غیرفعال و daily زمان را جلو می‌برد، cancel فقط همان کاربر، restart با store جدید روی همان فایل.
- [ ] **Step 2:** `uv run python -m pytest tests/test_reminders.py -q` → FAIL (module missing)
- [ ] **Step 3:** پیاده‌سازی schema و متدها + scheduler tick با `bot.send_message(chat_id, "⏰ ...")`.
- [ ] **Step 4:** همان تست PASS.
- [ ] **Step 5: Commit** — `feat: persistent reminder store and scheduler`

### Task 2: agent reminder tool و دستور /reminders

**Files:**
- Create: `src/agenttg/tools/reminder_tools.py`, `src/agenttg/telegram/reminder_handlers.py`
- Modify: `src/agenttg/tools/__init__.py`, `src/agenttg/telegram/app.py`, `src/agenttg/main.py` (مقداردهی `Deps.reminders`)
- Test: `tests/test_reminder_handlers.py`

**Interfaces:**
- Consumes: `ReminderStore`, `Deps`.
- Produces: `def reminder_tools() -> list[BaseTool]` با `create_reminder(text: str, run_at_iso: str, recurrence: str = "once", *, runtime: ToolRuntime) -> str` و `list_reminders(*, runtime) -> str`؛ `async on_reminders(deps, user_id, bot) -> tuple[str, InlineKeyboardMarkup]`؛ `async on_cancel_reminder(deps, reminder_id, user_id) -> str`.
- `Deps` فیلد `reminders: ReminderStore` دارد (در build_deps مقداردهی).
- ToolRuntime context شامل `user_id` و `chat_id` است؛ on_text context با `chat_id` تکمیل شود.

- [ ] **Step 1: تست قرمز** — tool remember ایجاد با `run_at_iso="2026-12-01T09:00:00+03:30"` و recurrence weekly؛ لیست فارسی شامل متن و دکمهٔ 🗑؛ cancel روی کاربر دیگر False.
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** پیاده‌سازی tool با `datetime.fromisoformat` (ناive UTC→timestamp)، handlers با دکمه‌ها و ثبت handlerها.
- [ ] **Step 4:** PASS + ruff.
- [ ] **Step 5: Commit** — `feat: reminder tool and list/cancel commands`

### Task 3: Briefing روزانه و /briefing now

**Files:**
- Create: `src/agenttg/briefing.py`
- Modify: `src/agenttg/telegram/app.py`, `src/agenttg/main.py`
- Test: `tests/test_briefing.py`

**Interfaces:**
- Consumes: `ReminderStore`, `web_search_tool`, `current_datetime_tool`.
- Produces: `async def build_briefing(deps, user_id) -> str` — تاریخ شمسی + یادآورهای امروز + حداکثر ۳ خبر AI با منبع؛ `async def send_briefing(deps, user_id, bot) -> str`؛ `/briefing now`.
- خطای جستجو → بخش خبر «امروز اخبار در دسترس نیست» نه شکست کل.

- [ ] **Step 1: تست قرمز** — با reminder امروز و فردا و خبر mock؛ فقط امروز در متن باشد، لینک خبر باشد، جستجوی خراب خطا ندهد.
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** پیاده‌سازی build/send + command + scheduler روزانه در main (زمان ۹:۰۰ تهران).
- [ ] **Step 4:** PASS.
- [ ] **Step 5: Commit** — `feat: daily AI-news briefing and /briefing now`

### Task 4: InlineQueryHandler

**Files:**
- Create: `src/agenttg/telegram/inline_handlers.py`
- Modify: `src/agenttg/telegram/app.py`
- Test: `tests/test_inline.py`

**Interfaces:**
- Consumes: `Deps.graph`, `ResponseStreamer` نیست؛ `on_text` نیست.
- Produces: `async def on_inline_query(deps, query, bot) -> None` — `query.query.strip()`؛ خالی → نتیجهٔ راهنما؛ غیرخالی → graph.ainvoke با `thread_id=f"inline-{query.from_user.id}"` و context user_id/chat_id؛ پاسخ را به `InlineQueryResultArticle` با `InputTextMessageContent` تبدیل و `answer_inline_query` با `cache_time=0` کند.
- خطای graph → نتیجهٔ فارسی «⚠️ سرویس موقتاً در دسترس نیست».

- [ ] **Step 1: تست قرمز** — خالی، سؤال معمولی، خطای graph؛ عنوان «پاسخ دستیار» و cache_time=0.
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** پیاده‌سازی + ثبت `InlineQueryHandler` در app.
- [ ] **Step 4:** PASS.
- [ ] **Step 5: Commit** — `feat: inline assistant in any chat`

### Task 5: کنترل حافظه و TTS از خود ربات

**Files:**
- Modify: `src/agenttg/telegram/app.py`, `src/agenttg/telegram/handlers.py`, `src/agenttg/telegram/keyboards.py`
- Create: `src/agenttg/telegram/tts_handlers.py`
- Test: `tests/test_bot_control.py`

**Interfaces:**
- Produces: `/memory` با دکمهٔ ➕ (`mem:add`) → state `awaiting_memory[user_id]=True`؛ متن بعدی همان کاربر به fact تبدیل شود و نباید به graph برود. `/tts <text>` با انتخاب Mini/Lite (`tts:model:<m>`) و صدا (`tts:voice:<v>`)؛ `/voices` برای تغییر صدای پیش‌فرض.
- `on_tts(deps, user_id, chat_id, text, model, voice, bot) -> None` از `CillaVoiceClient.synthesize` و `wav_to_ogg` استفاده کند؛ خطای Cilla پیام فارسی.
- `/settings` دکمهٔ انتخاب Mini/Lite و `/voices` صداها را نشان دهد.

- [ ] **Step 1: تست قرمز** — افزودن fact با دو پیام، پیام کاربر دیگر به graph نرود، tts با FakeCilla و انتخاب مدل، خطای صوتی فارسی.
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** پیاده‌سازی flowها و callbackها.
- [ ] **Step 4:** PASS + ruff.
- [ ] **Step 5: Commit** — `feat: memory and TTS control without mini app`

### Task 6: Watchdog و launcher

**Files:**
- Create: `scripts/watchdog.ps1`
- Modify: `start-all.bat`
- Test: `tests/test_watchdog_script.py` (متن/منطق خواندن فایل، نه اجرای واقعی)

**Interfaces:**
- Produces: حلقه هر ۶۰ ثانیه با بررسی `agenttg.main`, Cilla `/api/status`, و Cloudflare process؛ restart همان مسیرها؛ استخراج URL جدید از خروجی cloudflared و اجرای `uv run python scripts/update_miniapp_url.py <url>`.

- [ ] **Step 1: تست قرمز** — فایل شامل مسیرهای restart، `Start-Sleep -Seconds 60`, `update_miniapp_url.py`, `trycloudflare.com` و healthchecks باشد.
- [ ] **Step 2:** FAIL (فایل نیست)
- [ ] **Step 3:** پیاده‌سازی watchdog + launcher با اجرای watchdog در پنجره جدا.
- [ ] **Step 4:** PASS + بررسی نحوی PowerShell (بدون اجرای حلقه).
- [ ] **Step 5: Commit** — `ops: self-healing watchdog and launcher`

### Task 7: Smoke و مستندات

**Files:**
- Create: `tests/test_daily_assistant_smoke.py`
- Modify: `README.md`, `AGENTS.md`

- [ ] **Step 1: تست قرمز** — build_deps با ReminderStore و `on_reminders` روی فیکسچرها؛ build_application شامل handlers جدید.
- [ ] **Step 2:** FAIL → **Step 3:** رفع wiring → **Step 4:** کل تست‌ها و ruff سبز → **Step 5: Commit** — `test: daily assistant wiring + docs`
