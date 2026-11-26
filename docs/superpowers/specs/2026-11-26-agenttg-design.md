# طراحی AgentTg — دستیار هوشمند پیشرفته تلگرام

**تاریخ:** ۲۰۲۶-۱۱-۲۶ · **نسخه:** 1.1 (ارتقای MCP/telegram-actions + لایهٔ UI/UX و Mini App) · **وضعیت:** در بازبینی مالک

---

## ۱. خلاصه و اهداف

AgentTg یک AI agent حرفه‌ای روی بستر تلگرام است که هم‌زمان سه هدف را دنبال می‌کند:

1. **ابزار شخصی:** دستیار روزمرهٔ مالک (چت، تحقیق، حافظه، صوت فارسی)
2. **محصول تجاری:** استقرار نسخهٔ اختصاصی (single-tenant) برای مشتریان با config یک‌فایلی — نه SaaS چندمستأجری
3. **نمونه‌کار:** نمایش عمق فنی در معماری agent (LangGraph)، MCP و مهندسی صوت فارسی

**مأموریت هسته:** ترکیبی از چت‌بات کامل و دستیار حرفه‌ای — با مرجع رفتاری ربات Mira (mira.tg): حافظهٔ ساخت‌یافته، مشارکت گروهی، ویس دوطرفه، ابزارهای گسترده، و تأیید انسانی برای اکشن‌های حساس.

**دامنهٔ v1 (تأییدشده):** چت هوشمند + حافظهٔ مکالمه، جستجوی وب و تحقیق، حافظهٔ بلندمدت کاربر، پیام صوتی (STT/TTS)، ابزارهای پیشرفتهٔ Tier 2، لایهٔ MCP با سرور telegram-actions.

**خارج از دامنهٔ v1 (roadmap):** یادآور/تسک زمان‌بندی‌شده، RAG اسناد، تولید/درک ویدیو، چندagentی، کاتالوگ Skill، OAuth integrations، پنل ادمین، لایهٔ کریپتو.

## ۲. تصمیمات معماری کلیدی (با دلیل)

| تصمیم | انتخاب | دلیل |
|---|---|---|
| فریمورک agent | **LangGraph / LangChain 1.x** | انتخاب مالک پروژه. نقاط قوت استفاده‌شده: checkpointer، store، middleware خلاصه‌سازی، streaming. نسخه‌ها pin می‌شوند (langchain + langgraph + langchain[mcp]) |
| کتابخانهٔ تلگرام | **python-telegram-bot ≥ 21** | تجربهٔ موجود از bot.py پروژهٔ Cilla؛ الگوهای throttled-edit و concurrent_updates بازاستفاده می‌شوند |
| موتور LLM | **4 provider با init_chat_model** | OpenAI، Anthropic، Google Gemini، OpenAI-compatible (لوکال/سرویس‌های داخلی) |
| سرویس صوت | **Cilla به‌صورت پروسهٔ جداگانه** | کد موجود و تست‌شده؛ مدیریت RAM مستقل؛ تعویض provider صوتی برای مشتری |
| STT موتور پیش‌فرض | **تعیین با بنچمارک (گیت کیفیت)** | wav2vec2 فعلی روی i5-7500 کندتر از زمان واقعی است؛ faster-whisper turbo int8 گزینهٔ رقیب |
| داده | SQLite (dev) → Postgres (prod) | سوییچ با config؛ checkpointer و store هر دو این مسیر را دارند |
| استقرار | ویندوز dev (polling) → Docker Compose روی لینوکس | بدون نیاز به دامنه/SSL در توسعه |

## ۳. معماری کلی

دو پروسهٔ جداگانه:

```
Telegram Cloud
      │ polling (dev) / webhook (prod, اختیاری)
┌─────▼──────────────────────────────────────────────┐
│ AgentTg (پروسهٔ اصلی, Python 3.11+)                 │
│  Telegram Layer (PTB) → Voice Pipeline → LangGraph  │
│      Agent Core (create_agent + middleware)         │
│      ├── checkpointer: AsyncSqliteSaver→Postgres    │
│      ├── store: حافظهٔ بلندمدت per-user              │
│      └── Tool Layer (3 tier + MCPAdapter)           │
└──────┬──────────────────────────────┬───────────────┘
       │ REST localhost:8000          │ MCP (stdio/HTTP)
┌──────▼───────────────┐   ┌──────────▼──────────────┐
│ Cilla Voice Service  │   │ telegram-actions        │
│ (پروژهٔ موجود، بدون   │   │ (FastMCP, first-party)  │
│  تغییر کد در v1)     │   │ + هر سرور MCP خارجی      │
└──────────────────────┘   └─────────────────────────┘
```

- **چرا دو پروسه:** کد Cilla اثبات‌شده است؛ جداسازی یعنی RAM مستقل (STT 1.3GB فقط lazy-load می‌شود)، ایزوله‌شدن خطا، و تعویض سرویس صوتی مشتری بدون دست‌زدن به هسته.
- **جریان پیام متنی:** دریافت → middleware احراز/نرخ‌محدودیت → graph.invoke با `thread_id = chat_id` → ابزارها در صورت نیاز → پاسخ streaming با ویرایش تدریجی پیام.
- **جریان ویس:** دانلود → `POST /api/stt` → نمایش رونویسی به کاربر → متن وارد graph → پاسخ → در حالت صوتی: آماده‌سازی متن → `POST /api/tts` → WAV→OGG Opus (ffmpeg) → voice note.

## ۴. هستهٔ agent و routing

- `create_agent` با ابزارها + دو middleware:
  - `SummarizationMiddleware` (مدل ارزان utility) برای مدیریت context بلند
  - middleware سفارشی تزریق حافظهٔ بلندمدت (تا ~۵۰ آیتم) به system prompt
- **routing پیکربندی‌محور:**
  - `main_model`: مدل اصلی پاسخ‌دهی (پیش‌فرض: مدل قوی-ارزان؛ قابل تغییر)
  - `utility_model`: خلاصه‌سازی و استخراج حافظه
  - `fallback_chain`: در خطای 429/5xx/timeout، provider بعدی خودکار امتحان می‌شود
- `/model` در تلگرام برای تعویض مدل اصلی در لحظه (ویژهٔ مالک — مقایسهٔ مدل‌ها)
- **پرسونا:** system prompt از config (per-instance) + تاریخ/ساعت جاری با تقویم شمسی؛ پیش‌فرض: دستیار فارسی‌زبان دقیق و صمیمی
- **خطا:** retry با tenacity در لایهٔ provider؛ شکست همهٔ fallbackها → پیام شفاف فارسی + لاگ ساخت‌یافته

## ۵. حافظه

| نوع | سازوکار | دسترسی |
|---|---|---|
| کوتاه‌مدت | checkpointer (AsyncSqliteSaver → AsyncPostgresSaver)، thread per chat | خودکار؛ `/new` = thread تازه |
| بلندمدت | LangGraph Store، namespace per-user، آیتم = fact (متن، دسته، زمان) | تزریق به system prompt هر نوبت + ابزار |

- v1 عمداً بدون embedding/semantic search (YAGNI آگاهانه — single-user، تعداد fact کم). فاز RAG در roadmap.
- ابزارهای حافظه: `remember(fact, category)`، `forget` + دستور `/memory` (مشاهده/حذف توسط کاربر).
- prompt به agent می‌گوید چه چیزهایی ارزش ذخیره دارند: نام‌ها، ترجیحات، پروژه‌ها، تصمیم‌ها.

## ۶. لایهٔ ابزار (سه‌tier)

### Tier 1 — هستهٔ بومی (@tool)
| ابزار | کار | پیاده‌سازی |
|---|---|---|
| `web_search` | جستجوی وب به‌روز | Tavily (رایگان ۱۰۰۰/ماه) + fallback بدون‌کلید DuckDuckGo |
| `fetch_url` | خواندن محتوای صفحه | httpx + استخراج متن تمیز |
| `remember` / `forget` | حافظهٔ بلندمدت | Store |
| `datetime` | تاریخ/ساعت + شمسی | jdatetime |

### Tier 2 — پیشرفتهٔ بومی (@tool)
| ابزار | کار | نکته |
|---|---|---|
| `generate_image` | تولید تصویر | فقط اگر کلید در config باشد |
| `run_python` | اجرای کد در sandbox | **Pyodide (WASM)** — بدون fs/شبکه، امن روی ویندوز |
| `summarize_youtube` | خلاصهٔ ویدیو | youtube-transcript-api |

- **درک عکس (ویژن) ابزار نیست:** عکس دریافتی مستقیماً به context مدل ویژن‌دار (Gemini/GPT-4o) وارد می‌شود — در جریان پیام، نه به‌صورت tool-call.

- همهٔ ابزارها: timeout، سقف اندازهٔ نتیجه، بدون دسترسی shell/فایل‌سیستم.
- پاسخ‌های تحقیقی **منبع (لینک) ذکر می‌کنند**.

### Tier 3 — داینامیک از طریق MCP (`langchain.mcp` / MCPAdapter)
- سرورها از `config.yaml` (ساختار `mcpServers` استاندارد) — افزودن سرور = بدون تغییر کد.
- ترنسپورت: stdio و streamable HTTP. نام ابزارها با پیشوند سرور (`server__tool`).
- **Presets آمادهٔ پیکربندی (پوشهٔ `presets/*.yaml`):** دستورالعمل‌های تست‌شدهٔ اتصال به سرورهای MCP شناخته‌شده + یادداشت امنیتی و فهرست ابزارهای هرکدام؛ فعال‌سازی همیشه opt-in و پیش‌فرض خاموش:
  - `preset-filesystem` — رسمی (server-filesystem)، محدود به یک دایرکتوری workspace مشخص
  - `preset-fetch` — خواندن صفحات وب از طریق MCP
  - `preset-github` — رسمی (GitHub MCP): خواندن issue/PR/repo (حالت read-only پیش‌فرض)
  - `preset-sqlite` — رسمی: کوئری‌خوانی دیتابیس
  - `preset-web-search` — سرور جستجوی جایگزین (Brave/DDG)
  - `preset-youtube-transcript` — زیرنویس ویدیو
  - `preset-notion` / `preset-gdrive` — جامعه‌ای؛ فقط با توکن اختصاصی مشتری
- **حاکمیت ابزارها:** سقف تعداد tool per سرور، timeout و سقف نتیجه برای همهٔ فراخوانی‌های MCP، جداسازی خطا (کرش یک سرور، بقیه را نمی‌برد)، و صفحهٔ مستندات در README با جدول «سرور ← ابزارها ← ریسک».

**⭐ سرور first-party `telegram-actions` (FastMCP) — پلتفرم اکشن تلگرام:**

ابزارها در ۵ دامنه:

| دامنه | ابزارها |
|---|---|
| **پیام‌رسانی** | `send_message`، `send_with_buttons` (inline keyboard JSON)، `reply`، `edit_message`، `delete_messages` (batch)، `forward_messages`، `copy_message`، `send_file/photo/video/voice/audio`، `send_album`، `react` (ری‌اکشن)، `send_poll`، `send_location`، `send_contact` |
| **خواندن و تحلیل** | `search_chat_history` (کوئری + بازهٔ تاریخ + نام فرستنده)، `get_message`، `get_recent_media`، `chat_stats` (آمار ۲۴ ساعت — پایهٔ «امروز گروه چه خبر؟»)، `get_chat_info`، `get_chat_members` |
| **مدیریت چت (ادمین)** | `pin/unpin`، `set_chat_title/description/photo`، `create/revoke_invite_link`، `ban/unban/mute_member`، `set_chat_permissions` |
| **پروفایل بات** | `get_me`، `set_bot_commands`، `set_my_description`، `set_profile_photo` |
| **رسانه و فرمت** | ارسال با HTML entities، شکستن خودکار پیام >۴۰۹۶ کاراکتر، آلبوم، caption |

**مدل امنیتی سه‌سطحی (حرفه‌ای، الگوی Mira):**
1. `read` — آزاد (ابزارهای خواندنی)
2. `write_chat` — نویسندگی در چت جاری کاربر؛ قابل config (پیش‌فرض آزاد با rate-limit)
3. `sensitive` — حذف، پیام به چت دیگر، عملیات ادمین → **اجباری: تأیید inline ✅/❌ از مالک + ثبت در audit log**

**مهندسی:**
- **Audit log** در دیتابیس: (چه کسی، چه اکشنی، چه زمانی، روی چه چیزی، نتیجه، تأییدکننده) — نمایش با `/audit`
- **`dry_run` mode:** اجرای آزمایشی هر اکشن بدون اثر واقعی (برای تست و دمو)
- Rate-limit per tool-call، chunking برای batchها، نگاشت خطاهای تلگرام (429/403/400) به خطای ساخت‌یافته
- Idempotency: هر اکشن با کلید یکتا — ارسال دوباره = خطای تکرار، نه دوباره‌کاری
- deployment جدا: stdio در ویندوز dev؛ streamable HTTP در Docker Compose

## ۷. خط لولهٔ صوتی

**STT (ورودی):**
1. دانلود → `POST /api/stt` Cilla → رونویسی
2. رونویسی به کاربر نمایش داده می‌شود («🎙 متن پیام شما: …») — شفافیت و امکان اصلاح خطای ASR
3. **گیت کیفیت (اجباری در پلن):** بنچمارک wav2vec2 در برابر faster-whisper large-v3-turbo int8 با ویس واقعی تلگرام روی i5-7500؛ معیار RTF + CER با مرجع دستی؛ بازنده حذف. تعویض موتور در `stt.py` سرویس Cilla انجام می‌شود (ماژولار).

**TTS (خروجی):**
- `/voice off|on|auto` — off پیش‌فرض؛ auto یعنی ویس بفرستی، صوتی جواب بگیری
- در حالت صوتی agent **خلاصهٔ کوتاه گفتاری** تولید می‌کند (سنتز بلند روی CPU = انتظار چنددقیقه‌ای)؛ متن کامل در پیام متنی همراه
- آماده‌سازی متن: حذف markdown/لاتین/ایموجی (نرمال‌ساز Cilla لاتین را حذف می‌کند)، اعداد→حروف (خود Cilla)
- مدل پیش‌فرض Lite (کیفیت)؛ Mini در config برای سرعت؛ صداها: پریسا/سارا/امیر با `/settings`
- متن بلند: job API با پیشرفت جمله‌به‌جمله + دکمهٔ لغو (الگوی bot.py)
- UX: نشانگر record_voice در حین سنتز، پیشرفت با throttle 4s (ضد 429)

**محدودیت‌های لایسنس (ثبت‌شده):**
- وزن‌های Cilla: CC BY-NC 4.0 — شخصی مجاز؛ تجاری نیازمند مجوز از oncillaai.com یا تعویض provider صوتی از طریق config (معماری هر دو را باز نگه می‌دارد)
- پارامترهای `models/*/config.yaml` در Cilla (سه فلگ متنی) هرگز true نشوند

## ۸. لایهٔ تلگرام و UI/UX (تحقیق‌محور)

**منابع این طراحی:** راهنمای رسمی بات‌های تلگرام (core.telegram.org/bots/guidelines و /features)، الگوهای GramIO UX، و مستندات رسمی Mini App — به‌علاوهٔ قابلیت جدید **Streaming Replies** (پیش‌نویس زندهٔ پاسخ) در Bot API.

### ۸.۱. اصول UX (قواعد سخت‌گیرانه)

1. **Button-first:** کاربر تلگرام دکمه می‌زند، تایپ نمی‌کند. `/start` = hero کوتاه + ۴ tile شیشه‌ای (💬 گفتگو، ⚙️ تنظیمات، 🧠 حافظه، ❓ کمک) — هرگز دیوارِ متنِ «راهنما را بخوانید». دستورها فقط shortcut کاوش‌اند: ثبت با `setMyCommands`، حداکثر ۵ مورد، scope-based (دستورهای مالک فقط برای مالک نمایش داده می‌شود)، فارسی‌سازی کامل
2. **Edit-in-place:** ناوبری همیشه یک پیام زنده را بازنویسی می‌کند (`editMessageText`) — پیام جدید فقط برای رویدادها و نتایج. چت تمیز می‌ماند؛ حس «اپ» نه «چت‌بات»
3. **منوهای تودرتو:** حداکثر ۳ سطح، ۴–۶ دکمه در هر لایه، breadcrumb در متن (`⚙️ تنظیمات · خانه › صدا`)، دکمهٔ ◀ Back در همهٔ صفحه‌ها + 🏠 Home از سطح دوم به بعد — **هیچ dead-endی وجود ندارد**
4. **Feedback فوری:** `answerCallbackQuery` روی هر callback (سه حالت: بی‌صدا برای ناوبری، toast برای تأیید کوتاه، alert فقط برای خطا)؛ هر اکشن >۳۰۰ms بلافاصله placeholder («⏳ در حال جستجو…») می‌گیرد و با throttle ~۲ ثانیه‌ای progress می‌خورد
5. **Streaming بومی:** در نسخه‌های Bot API جدید از `sendMessageDraft` (پیش‌نویس زنده + دکمهٔ Stop) استفاده می‌شود؛ fallback خودکار به edit-in-place با throttle 2s در APIهای قدیمی‌تر — agent را می‌توان **در حین تولید متوقف کرد** (لغو graph.invoke از طریق دکمهٔ Stop)
6. **فارسی اول:** RTL کامل، لهجهٔ رسمی-صمیمی، اعداد فارسی در UI، هدینگ‌ها با فونت وزیرمتن (در Mini App)، پیام‌های خطا انسانی («سرویس صوتی مشغول است — چند لحظه بعد دوباره امتحان کنید» + دکمهٔ 🔁 تلاش مجدد) — **هیچ stack traceی به کاربر نمی‌رسد**
7. **قالب پاسخ:** HTML entities؛ تیتر بولد، لیست، blockquote برای منابع با لینک؛ شکستن خودکار >۴۰۹۶ کاراکتر با ادامهٔ طبیعی

### ۸.۲. جریان‌های کلیدی

- **Onboarding (`/start`):** hero یک‌خطی + «سلام 👋 من دستیار هوشمند توییست» + ۴ tile + hint کوتاه دربارهٔ ویس — بدون آموزش طولانی
- **تنظیمات (چت):** منوی inline با toggle فوری (فقط سوییچ، بدون پیام جدید): حالت صوتی، مدل صدا، مدل LLM (مالک)، زبان پاسخ — با نمایش مقدار فعلی روی خود دکمه (✓)
- **گروه:** فعال‌سازی با @mention یا ریپلای؛ پاسخ‌های گروهی کوتاه‌تر؛ نام فرستنده در context؛ حالت «خلاصه‌سازی چت» با دامنهٔ زمانی
- **ویس:** نشانگر record_voice حین سنتز؛ پیشرفت جمله‌به‌جمله با throttle؛ دکمهٔ ⛔ لغو؛ caption پیام صوتی = خلاصهٔ متن

### ۸.۳. ⭐ Mini App — پنل تنظیمات و داشبورد (جدید در v1)

یک Mini App سبک (React + Vite + `@vkruglikov/react-telegram-web-app`) که از دکمهٔ menu بات باز می‌شود — بخش بصری اصلی نمونه‌کار:

**سه صفحه:**
1. **⚙️ تنظیمات:** مدل LLM، حالت صوتی و صدای TTS، پرسونا (نام و لحن دستیار)، زبان — با MainButton بومی تلگرام برای ذخیره
2. **🧠 حافظه:** لیست factهای کاربر به‌صورت کارت (section-bg با radius 14px، هدر uppercase) + جستجو + حذف با رنگ destructive بومی
3. **📊 داشبورد (مالک):** وضعیت سرویس‌ها (agent / Cilla / MCP servers)، مصرف توکن و هزینهٔ تخمینی هر مدل در ۷ روز، تعداد مکالمه‌ها، audit log آخرین اکشن‌های حساس

**استانداردهای رعایت‌شده (از مستندات رسمی):**
- اعتبارسنجی `initData` با HMAC-SHA256 (کلید = HMAC توکن بات با رشتهٔ `WebAppData`) + بررسی تازگی `auth_date` — هرگز `initDataUnsafe` معتبر فرض نمی‌شود
- رنگ‌ها فقط از `themeParams` (CSS variables مثل `--tg-theme-bg-color`) — هرگز هاردکد نه؛ حالت روشن/تاریخ خودکار
- `ready()`/`expand()` در اولین رندر، BackButton بومی، safe-area، انیمیشن 60fps، موبایل-اول
- Backend: endpointهای REST کوچک روی همان پروسهٔ agent (`/api/webapp/*`) با احراز از initData

**سروینگ:** prod از طریق HTTPS (Caddy در Docker Compose، دامنهٔ مشتری)؛ dev با tunnel محلی (config اختیاری) — بدون آن Mini App در dev فقط لوکال تست می‌شود (ثبت‌شده به‌عنوان محدودیت شناخته‌شده)

## ۹. پیکربندی و داده

- `pydantic-settings` + `config.yaml` یک‌فایلی per-instance (توکن‌ها فقط env) — این فایل «استقرار اختصاصی مشتری» است
- ساختار config: bot (token_env, admins, allowlist, polling/webhook) · models (main, utility, fallbacks, api_keys_env) · voice (cilla_base_url, mode, model, voice) · tools (tavily_key_env, image_enabled) · mcp_servers (dict استاندارد + فعال‌سازی از presets) · telegram_actions (سطوح امنیتی، allowlist، rate-limit) · webapp (domain, dev_tunnel)
- SQLite فایل در dev؛ Postgres در prod؛ مهاجرت با سوییچ config
- secrets هرگز در git؛ `.env.example` مستند

## ۱۰. امنیت

- allowlist کاربران + نقش مالک (تأیید اکشن‌ها، /model)
- allowlist اکشن‌های telegram-actions per-instance
- هر ابزار/سرور MCP: timeout، سقف نتیجه؛ Pyodide بدون fs/شبکه
- URLهای webhook فقط با secret_token تلگرام؛ CORS خاموش (فقط پروسه‌های لوکال)
- لاگ ساخت‌یافته بدون محتوای خصوصی حساس در سطح info

## ۱۱. تست

- pytest آفلاین: هستهٔ graph با مدل fake، ابزارها با httpx mock، telegram-actions با فیک PTB (الگوی ۸۷ تست Cilla)
- تست صوتی end-to-end اختیاری (وزن‌ها لازم) با pytest marker
- CI: GitHub Actions — ruff + pytest روی ویندوز و لینوکس
- گیت کیفیت STT: گزارش بنچمارک در docs (RTF + CER) پیش از تعیین موتور پیش‌فرض

## ۱۲. استقرار

- **dev ویندوز:** `run.bat` + uv، سرویس Cilla جدا (run.bat موجود)، polling
- **prod لینوکس:** Docker Compose — سرویس‌ها: agent، telegram-actions، postgres، cilla، **caddy** (HTTPS برای Mini App و webhook اختیاری)؛ ffmpeg داخل ایمیج agent
- پکیج‌بندی نمونه‌کار: README دوزبانه + معماری + **دموی GIF از streaming و Mini App**

## ۱۳. معیارهای موفقیت v1

1. مکالمهٔ چندنوبتهٔ فارسی با streaming قابل‌مشاهده (پیش‌نویس زنده یا edit-in-place) و حافظهٔ کوتاه/بلندمدت پایدار پس از restart
2. سؤال تحقیقی → جستجو → پاسخ با منبع، زیر ~۳۰ ثانیه
3. ویس ۳۰ثانیه‌ای → رونویسی نمایش‌داده‌شده → پاسخ؛ با RTF موتور STT منتخب ≤ ~1.5x
4. حالت صوتی: پاسخ کوتاه صوتی فارسی قابل‌فهم (CER سنتز ≤ خط پایهٔ فعلی Lite)
5. `pin` یک پیام گروه از طریق گفتگوی طبیعی → تأیید inline ✅/❌ → اجرا → ثبت در audit log (قابل مشاهده با `/audit`)
6. افزودن یک سرور MCP خارجی از presets فقط با ویرایش config — بدون تغییر کد
7. UX: هیچ dead-end در منوها، feedback هر دکمه <۳۰۰ms، Mini App با سه صفحهٔ تنظیمات/حافظه/داشبورد که تم تلگرام را دنبال می‌کند
8. ruff + pytest سبز در CI (ویندوز/لینوکس)

## ۱۴. Roadmap پس از v1

1. یادآور و تسک زمان‌بندی‌شده (PTB JobQueue)
2. RAG اسناد (PDF/txt دریافتی + semantic search در حافظه)
3. چندagentی با subgraph
4. کاتالوگ Skill (الگوی skills.mira.tg)
5. OAuth integrations
6. پنل ادمین و billing برای مشتریان

---

## پیوست — یافته‌های تحقیق پشتیبان

- **Cilla (کد موجود مالک):** TTS Mini WER 23%/CER 5.4% و Lite WER 17%/CER 4.1% (n=5، ASR مرجع m3hrdadfi/wav2vec2-large-xlsr-persian-v3)؛ STT فعلی روی i5-7500 با RTF ~1.4–2.8x کندتر از زمان واقعی؛ API آماده: /api/tts، /api/tts/stream، /api/tts/job، /api/stt
- **بنچمارک‌های STT فارسی:** PSRB (arXiv 2505.21230) — faster-whisper بهترین متن‌باز (CER 13.7%)؛ WERهای Common Voice خوش‌بینانه‌اند. faster-whisper turbo: WER فارسی ~23% روی FLEURS، 1.4x realtime روی 4C/8T CPU؛ GPU انویدیا 10–20x
- **Mira (mira.tg):** مرجع رفتاری — حافظه، گروه، ویس، 1000+ integration، تأیید اکشن حساس، skills
- **MCP در LangChain 1.x:** `langchain[mcp]>=1.4` با `MCPAdapter` (stdio/HTTP)؛ جایگزین رسمی langchain-mcp-adapters
- **UX تلگرام (رسمی):** راهنمای بات‌ها — inline برای منو/تنظیمات (بدون رد در تاریخچه)، دستورهای سراسری /start /help /settings، منوی دکمه؛ Streaming Replies جدید (`sendMessageDraft` + Stop) برای پیش‌نویس زنده؛ الگوهای GramIO — button-first، edit-in-place، breadcrumb/Back/Home، answerCallbackQuery سه‌حالته، progress با throttle ~۲s، حداکثر ۳ سطح منو
- **Mini App (رسمی):** اعتبارسنجی initData با HMAC-SHA256(کلید = HMAC توکن با `WebAppData`)، themeParams/CSS variables به‌جای رنگ هاردکد، MainButton/BackButton/SettingsButton بومی، ready()/expand()، موبایل-اول و 60fps، کارت‌ها با section-bg و radius 14px
