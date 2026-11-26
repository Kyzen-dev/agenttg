# طراحی AgentTg — دستیار هوشمند پیشرفته تلگرام

**تاریخ:** ۲۰۲۶-۱۱-۲۶ · **نسخه:** 1.0 · **وضعیت:** تأییدشده توسط مالک پروژه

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
- **⭐ سرور first-party `telegram-actions` (FastMCP):**
  - خواندنی: `get_chat_info`، `search_chat_history` (پایهٔ خلاصه‌سازی چت و درک گروه — الگوی Mira)
  - نوشتنی: `send_message`، `edit_message`، `delete_message`، `pin`، `forward`، `react`، `send_file/photo/voice`، `create_poll`
  - امنیت: اکشن‌های حساس (حذف، ارسال به کانال/گروه‌های دیگر) به‌طور پیش‌فرض نیازمند **تأیید inline ✅/❌** از مالک؛ allowlist در config
  - deployment جدا (stdio در ویندوز dev؛ streamable HTTP در Docker)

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

## ۸. لایهٔ تلگرام و UX

- تک‌چت و گروه: فعال‌سازی در گروه با @mention یا ریپلای؛ `thread_id = chat_id` گروه؛ نام فرستنده در context
- دستورها: `/new` `/memory` `/voice` `/model` `/settings` `/status` `/help`
- streaming پاسخ با ویرایش تدریجی + throttle
- تأیید اکشن حساس: پیام ✅/❌ با انقضا؛ فقط مالک instance
- احراز هویت: allowlist کاربران در config؛ غریبه‌ها بی‌پاسخ
- `concurrent_updates=True` — پردازش هم‌زمان کاربران بلاک نمی‌شود

## ۹. پیکربندی و داده

- `pydantic-settings` + `config.yaml` یک‌فایلی per-instance (توکن‌ها فقط env) — این فایل «استقرار اختصاصی مشتری» است
- ساختار config: bot (token_env, admins, allowlist, polling/webhook) · models (main, utility, fallbacks, api_keys_env) · voice (cilla_base_url, mode, model, voice) · tools (tavily_key_env, image_enabled) · mcp_servers (dict استاندارد)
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
- **prod لینوکس:** Docker Compose — سرویس‌ها: agent، telegram-actions، postgres، cilla؛ ffmpeg داخل ایمیج agent
- پکیج‌بندی نمونه‌کار: README دوزبانه + معماری + دموی GIF

## ۱۳. معیارهای موفقیت v1

1. مکالمهٔ چندنوبتهٔ فارسی با streaming و حافظهٔ کوتاه/بلندمدت پایدار پس از restart
2. سؤال تحقیقی → جستجو → پاسخ با منبع، زیر ~۳۰ ثانیه
3. ویس ۳۰ثانیه‌ای → رونویسی نمایش‌داده‌شده → پاسخ؛ با RTF موتور STT منتخب ≤ ~1.5x
4. حالت صوتی: پاسخ کوتاه صوتی فارسی قابل‌فهم (CER سنتز ≤ خط پایهٔ فعلی Lite)
5. `pin` یک پیام گروه از طریق گفتگوی طبیعی با تأیید inline — end-to-end
6. افزودن یک سرور MCP خارجی فقط با ویرایش config — بدون تغییر کد
7. ruff + pytest سبز در CI (ویندوز/لینوکس)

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
