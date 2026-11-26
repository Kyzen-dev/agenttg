# پلن پیاده‌سازی فاز A — هستهٔ AgentTg و چت

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** بات تلگرامی که با چت چندنوبتهٔ فارسی (streaming)، routing چندمدلی با fallback، حافظهٔ کوتاه/بلندمدت و ۴ ابزار هسته کار می‌کند.

**Architecture:** پروسهٔ واحد Python: PTB (polling) → auth middleware → LangGraph `create_agent` با checkpointer/store روی SQLite. پاسخ با ResponseStreamer (edit-in-place، throttle ~۲s، chunk ۴۰۹۶).

**Tech Stack:** Python 3.11+، python-telegram-bot ≥21، langchain ≥1 + langgraph ≥1، pydantic-settings، httpx، jdatetime، ddgs، pytest/pytest-asyncio/ruff/respx.

**Spec:** `docs/superpowers/specs/2026-11-26-agenttg-design.md` (v1.1 — بخش‌های ۲، ۳، ۴، ۵، ۶-Tier1، ۸.۱، ۸.۲)

**پلن‌های بعدی (هرکدام بعد از اتمام فاز قبل نوشته می‌شوند):** B صوت · C MCP/telegram-actions · D UX/Mini App · E استقرار.

## Global Constraints

- Python `>=3.11`؛ همهٔ کد async-first؛ پکیج‌ها با uv (`uv add`، `uv run pytest`)
- توکن‌ها/کلیدها فقط از env؛ در YAML با سینتکس `${VAR}`؛ هرگز در git
- رشته‌های UI فارسی استاندارد + ZWNJ (U+200C) حفظ شود
- پیام تلگرام ≤۴۰۹۶ کاراکتر → شکستن خودکار
- throttle ویرایش پیام ۲.۰ ثانیه (ضد 429)
- auth: کاربر غیرمجاز → پاسخ «⛔ دسترسی ندارید»؛ هیچ پردازشی انجام نشود
- خطای LLM/ابزار → پیام فارسی انسانی؛ stack trace هرگز به کاربر
- lint: `ruff check .` باید سبز باشد؛ تست‌ها آفلاین (شبکه mock می‌شود)
- هر تسک: تست اول (قرمز) → پیاده‌سازی → سبز → commit جدا

## Review Focus

1. **پیام >۴۰۹۶ کاراکتر** — کاربر انتظار دارد پاسخ کامل در چند پیام پیوسته برسد، نه بریده‌شدن/خطا → تست در Task 9
2. **429 تلگرام هنگام editهای پیاپی streaming** — انتظار: توقف ویرایش با throttle و یک edit نهایی → تست در Task 9
3. **قطعی همهٔ providerهای LLM** — انتظار: پیام «⚠️ سرویس موقتاً در دسترس نیست…» + دکمهٔ 🔁، بدون کرش پروسه → تست در Task 11
4. **تاریخچهٔ بلند بی‌مرز** — انتظار: خلاصه‌سازی خودکار بعد از آستانه، نه خطای context window → تست در Task 8
5. **سؤال تاریخ «امروز چندمه؟»** — انتظار: پاسخ درست شمسی بدون ابزار اضافی کاربر → تست در Task 5

---

### Task 1: اسکلت پروژه و لودر config

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `config.example.yaml`
- Create: `src/agenttg/__init__.py`, `src/agenttg/config.py`
- Test: `tests/conftest.py`, `tests/test_config.py`

**Interfaces:**
- Produces: `Settings` (nested: `bot: BotSettings(token, admin_ids: list[int], allowed_user_ids: list[int])`, `models: ModelsSettings(main: str, utility: str, fallbacks: list[str], base_url: str | None, api_key_env_map)`, `persona: PersonaSettings(name: str, tone: str)`, `db: DbSettings(sqlite_path: Path, postgres_dsn: str | None)`, `tools: ToolSettings(tavily_api_key: str | None)`), `def load_settings(config_path: Path) -> Settings` — `${VAR}` در مقادیر YAML از os.environ resolve می‌شود؛ متغیر resolve‌نشده → `ConfigError` با پیام فارسی.
- Produces: فیکسچرهای `tests/conftest.py`: `settings` (tmp_path YAML)، `make_settings(tmp_path, **overrides)`.

- [ ] **Step 1: pyproject و وابستگی‌ها را بساز** — `uv init`؛ deps: `python-telegram-bot>=21.10`, `langchain>=1.0`, `langgraph>=1.0`, `langgraph-checkpoint-sqlite>=2`, `langchain-openai>=1`, `langchain-anthropic>=1`, `langchain-google-genai>=3`, `pydantic-settings>=2`, `pyyaml`, `httpx>=0.27`, `tenacity`, `jdatetime`, `ddgs`؛ dev: `pytest>=8`, `pytest-asyncio`, `ruff`, `respx`. `[tool.pytest.ini_options] asyncio_mode="auto"`, `pythonpath=["src"]`. `.gitignore`: `.venv/`, `__pycache__/`, `*.db`, `.env`, `data/`.
- [ ] **Step 2: تست failing بنویس**

```python
def test_load_settings_resolves_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123:ABC")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("bot:\n  token: ${BOT_TOKEN}\n  admin_ids: [111]\n  allowed_user_ids: [111, 222]\nmodels:\n  main: openai:gpt-4o-mini\n  utility: openai:gpt-4o-mini\n  fallbacks: [anthropic:claude-haiku-4-5]\npersona:\n  name: دستیار\n  tone: صمیمی و دقیق\ndb:\n  sqlite_path: data/agenttg.db\ntools:\n  tavily_api_key: null\n", encoding="utf-8")
    s = load_settings(cfg)
    assert s.bot.token == "123:ABC" and 222 in s.bot.allowed_user_ids
    assert s.models.main == "openai:gpt-4o-mini"

def test_missing_env_raises_persian(tmp_path, monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        load_settings(make_yaml_with("${BOT_TOKEN}", tmp_path))
```

- [ ] **Step 3:** `uv run pytest tests/test_config.py -v` → FAIL (ModuleNotFoundError)
- [ ] **Step 4:** `config.py` پیاده‌سازی شود: مدل‌های pydantic nested + resolver `${VAR}` با regex، خطای resolve‌نشده → `ConfigError("متغیر محیطی {name} تنظیم نشده است")`. `config.example.yaml` + `.env.example` مطابق تست.
- [ ] **Step 5:** `uv run pytest tests/test_config.py -v` → PASS؛ `ruff check .` سبز
- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: project scaffold and settings loader"`

### Task 2: رجیستری مدل‌ها و fallback

**Files:**
- Create: `src/agenttg/models_registry.py`
- Test: `tests/test_models_registry.py`

**Interfaces:**
- Consumes: `Settings.models`
- Produces: `def build_main_model(settings) -> BaseChatModel` (main + `with_fallbacks` به‌ترتیب `fallbacks`), `def build_utility_model(settings) -> BaseChatModel`. پیشوند `openai-compatible:<model>` → `ChatOpenAI(model, base_url=settings.models.base_url, api_key=...)`؛ بقیه به `init_chat_model(spec)` سپرده می‌شود. spec ناشناخته → `ConfigError` فارسی.

- [ ] **Step 1: تست failing** — با `respx`/monkeypatch، فقط منطق انتخاب را تست کن: `build_main_model` روی settings با main=`openai-compatible:qwen` و `base_url="http://localhost:11434/v1"` → `ChatOpenAI` با `openai_api_base` درست؛ fallback chain order assert شود (`model_with_fallbacks.fallback` لیست به‌ترتیب). (بدون فراخوانی شبکه — فقط ساخت آبجکت.)
- [ ] **Step 2:** `uv run pytest tests/test_models_registry.py -v` → FAIL
- [ ] **Step 3:** پیاده‌سازی با `init_chat_model` + شاخهٔ openai-compatible + `with_fallbacks(list)`
- [ ] **Step 4:** تست → PASS؛ ruff سبز
- [ ] **Step 5: Commit** — `feat: model registry with provider fallbacks`

### Task 3: حافظهٔ بلندمدت (Store)

**Files:**
- Create: `src/agenttg/memory.py`
- Test: `tests/test_memory.py`

**Interfaces:**
- Consumes: `langgraph.store.base.BaseStore`
- Produces: `@dataclass class MemoryFact(text: str, category: str, created_at: datetime)`؛ `class MemoryStore`:
  - `__init__(self, store: BaseStore)`
  - `async def remember(user_id: int, fact: str, category: str = "عمومی") -> None` — `store.put(("memories", str(user_id)), key=uuid4hex, value={"text":..., "category":..., "created_at": iso})`
  - `async def list_facts(user_id: int, limit: int = 50) -> list[MemoryFact]` — از `store.search` جدیدترین اول
  - `async def forget(user_id: int, text_prefix: str) -> bool` — اولین fact که با prefix شروع شود حذف (`store.delete`)؛ False اگر نبود
  - `async def injection_text(user_id: int) -> str` — سقف ۵۰ آیتم؛ خالی → `""`؛ بلوک: «🧠 چیزهایی که دربارهٔ کاربر می‌دانی: - [دسته] متن»

- [ ] **Step 1: تست failing با InMemoryStore** — remember×3 → list ترتیب و محتوا؛ forget موجود/غیرموجود؛ injection_text شامل همه + سقف ۵۰ (حلقهٔ ۶۰ آیتم → len==50)
- [ ] **Step 2:** pytest → FAIL
- [ ] **Step 3:** پیاده‌سازی `MemoryStore` روی BaseStore
- [ ] **Step 4:** pytest → PASS؛ ruff
- [ ] **Step 5: Commit** — `feat: long-term memory store`

### Task 4: سازندهٔ system prompt

**Files:**
- Create: `src/agenttg/prompts.py`
- Test: `tests/test_prompts.py`

**Interfaces:**
- Consumes: `PersonaSettings`, `MemoryStore.injection_text`
- Produces: `def build_system_prompt(persona: PersonaSettings, memories_text: str, now_text: str) -> str` — شامل: هویت (نام/لحن persona)، تاریخچهٔ حافظه (اگر غیرخالی)، `now_text` (تاریخ/ساعت جاری)؛ قاعدهٔ ذخیره‌سازی حافظه و ارجاع منبع (بخش ۵ و ۶ spec).

- [ ] **Step 1: تست failing** — خروجی شامل persona.name، persona.tone، رشتهٔ حافظه، now_text؛ با memories_text=""، عبارت حافظه در خروجی نباشد
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی خالص → **Step 4:** PASS + ruff → **Step 5: Commit** — `feat: system prompt builder`

### Task 5: ابزار datetime (شمسی)

**Files:**
- Create: `src/agenttg/tools/__init__.py`, `src/agenttg/tools/datetime_tool.py`
- Test: `tests/test_tools_datetime.py`

**Interfaces:**
- Produces: `def current_datetime_tool() -> BaseTool` — خروجی: «امروز …؛ ساعت …؛ تاریخ شمسی: …» با `jdatetime.date.today()` و weekday فارسی. تست با `freezegun`-style monkeypatch روی `datetime.datetime.now` در ماژول (تاریخ ثابت 2026-11-26 → «۵ آذر ۱۴۰۵»).

- [ ] **Step 1: تست failing** — ابزار را invoke کن؛ خروجی شامل «آذر ۱۴۰۵» باشد
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی با `@tool` → **Step 4:** PASS → **Step 5: Commit** — `feat: jalali datetime tool`

### Task 6: ابزار web_search (Tavily + fallback)

**Files:**
- Create: `src/agenttg/tools/web_search.py`
- Test: `tests/test_tools_web_search.py`

**Interfaces:**
- Consumes: `ToolSettings.tavily_api_key`
- Produces: `def web_search_tool(settings: ToolSettings) -> BaseTool` — schema: `query: str, max_results: int = 5`. Tavily: `POST https://api.tavily.com/search` (json: api_key, query, max_results) → نتایج قالب‌بندی: «<title>\n<url>\n<snippet>\n---» به‌ازای هر نتیجه. شرط‌های fallback به `ddgs.DDGS().text(query, max_results)`: کلید None / HTTP ≥400 / timeout. هر دو شکست → رشتهٔ فارسی «🔍 جستجو در دسترس نبود…». httpx client از `respx` mock می‌شود (client به‌صورت پارامتر تزریق‌پذیر: `web_search_tool(settings, client_factory=httpx.AsyncClient)`).

- [ ] **Step 1: تست failing** — سه تست: (a) موفقیت Tavily با respx → خروجی شامل title و url؛ (b) 500 از Tavily → نتیجه از DDG mock‌شده (monkeypatch `ddgs.DDGS`)؛ (c) هر دو خراب → پیام فارسی
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی (httpx + tenacity retry فقط برای 429؛ fallback طبق شرط‌ها) → **Step 4:** PASS → **Step 5: Commit** — `feat: web search tool with ddg fallback`

### Task 7: ابزار fetch_url

**Files:**
- Create: `src/agenttg/tools/fetch_url.py`
- Test: `tests/test_tools_fetch_url.py`

**Interfaces:**
- Produces: `def fetch_url_tool(client_factory=httpx.AsyncClient) -> BaseTool` — schema: `url: str`. GET با timeout=15، header UA؛ HTML → متن تمیز (حذف script/style، فاصله‌های تکراری)؛ سقف ۸۰۰۰ کاراکتر با «…[ادامه دارد]». خطا → «🔗 صفحه باز نشد: {دلیل فارسی}».

- [ ] **Step 1: تست failing** — respx HTML نمونه (شامل `<script>`) → خروجی بدون script و شامل متن اصلی؛ url نامعتبر → پیام فارسی؛ سقف ۸۰۰۰
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی → **Step 4:** PASS → **Step 5: Commit** — `feat: fetch url tool`

### Task 8: هستهٔ agent (graph + middleware + حافظهٔ مکالمه)

**Files:**
- Create: `src/agenttg/agent.py`, `src/agenttg/tools/__init__.py` (به‌روزرسانی: `build_core_tools(settings) -> list[BaseTool]`)
- Test: `tests/test_agent_core.py`

**Interfaces:**
- Consumes: Task 2–7
- Produces:
  - `async def build_graph(settings, checkpointer: BaseCheckpointSaver, store: BaseStore) -> CompiledStateGraph`
  - `class MemoryInjectionMiddleware(AgentMiddleware)` — `before_model` پرامپت سیستم را از `MemoryStore.injection_text(runtime.context.user_id)` بازنویسی می‌کند (build_system_prompt).
  - `class Deps(NamedTuple)`: `settings, graph, memory, checkpointer, store`
  - `def thread_id_for(chat_id: int) -> str` → `"chat-{chat_id}"`
- تست با `FakeChatModel` (langchain_core.language_models.fake_chat_models.GenericFakeChatModel یا fake مشابه که ToolCall برگرداند) — بدون شبکه.

- [ ] **Step 1: تست failing** — سه تست: (a) **پاسخ ساده:** graph.ainvoke پیام «سلام» با thread_id → خروجی آخر AIMessage محتوای فیک؛ (b) **tool roundtrip:** فیک مدل اول `AIMessage(tool_calls=[...current_datetime...])` سپس پاسخ نهایی → خروجی شامل «آذر ۱۴۰۵» و ToolMessage در state؛ (c) **تداوم thread:** دو invoke با همان thread_id، مدل فیک پیام قبلی را در history می‌بیند؛ (d) **تزریق حافظه:** store پر با fact → پیام system شامل متن fact؛ (e) **آستانهٔ خلاصه‌سازی:** تاریخچهٔ ۳۰ پیام فیک با SummarizationMiddleware(model=فیک، max_messages=10) → قبل از مدل فیک، خلاصه (AIMessage کوتاه فیک) جایگزین پیام‌های قدیمی
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی: `create_agent(model, tools, system_prompt=..., middleware=[SummarizationMiddleware(model=utility, ...), MemoryInjectionMiddleware(memory)])` + `builder.compile(checkpointer=checkpointer, store=store)`؛ ساخت system_prompt داخل middleware (شامل now_text با jdatetime). If langchain middleware API با نسخهٔ نصب‌شده فرق کرد، مطابق مستندات همان نسخه (hook `before_model`) — رفتار تست‌ها مرجع است، نه نام API.
- [ ] **Step 4:** PASS → **Step 5: Commit** — `feat: langgraph agent core with memory and summarization`

### Task 9: ResponseStreamer (streaming + throttle + chunk)

**Files:**
- Create: `src/agenttg/streaming.py`
- Test: `tests/test_streaming.py`

**Interfaces:**
- Consumes: PTB `Bot` (با فیک در تست)
- Produces: `class ResponseStreamer`:
  - `__init__(self, bot, chat_id: int, interval_s: float = 2.0, reply_to: int | None = None)`
  - `async def start() -> Message` — ارسال placeholder «⏳ در حال فکر کردن…»
  - `async def update(text: str) -> None` — اگر ≥interval از آخرین edit گذشته → edit؛ وگرنه ذخیره برای بعد (آخرین وضعیت همیشه eventually منتشر می‌شود)
  - `async def finish(text: str, reply_markup=None) -> list[Message]` — متن نهایی؛ >۴۰۹۶ → قطعه‌های ≤۳۹۰۰ در مرز خط؛ فقط اولی ویرایش پیام placeholder، بقیه پیام جدید
  - `async def cancel() -> None` — placeholder → «⛔ لغو شد»
  - خطای `telegram.error.RetryAfter` → انتظار به‌اندازهٔ e.retry_after سپس یک تلاش دیگر (فقط finish؛ updateها فقط skip)
- تست با `FakeBot` (کلاس ساده که edit_message_text/send_message را ضبط می‌کند؛ برای RetryAfter یک بار raise کند) + `asyncio` time فیک (monkeypatch `time.monotonic`).

- [ ] **Step 1: تست failing** — پنج تست: (a) updateهای پشت‌سرهم در <2s فقط یک edit؛ (b) بعد از 2s edit دوم؛ (c) finish با متن ۱۰۰۰۰ کاراکتر → ۳ پیام، هر قطعه ≤۳۹۰۰؛ (d) RetryAfter در finish → انتظار → تلاش دوم موفق؛ (e) cancel متن placeholder را عوض می‌کند
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی → **Step 4:** PASS → **Step 5: Commit** — `feat: response streamer with throttle and chunking`

### Task 10: احراز هویت تلگرام

**Files:**
- Create: `src/agenttg/telegram/__init__.py`, `src/agenttg/telegram/auth.py`
- Test: `tests/test_telegram_auth.py`

**Interfaces:**
- Consumes: `Settings.bot`
- Produces: `def is_allowed(settings, user_id: int) -> bool` (admin همیشه مجاز)، `def is_admin(settings, user_id: int) -> bool`، `class AuthMiddleware(BaseMessageHandlerMiddleware)` — کاربر غیرمجاز: `update.message.reply_text("⛔ دسترسی ندارید")` و توقف زنجیره (`raise ApplicationHandlerStop`)؛ مجاز: `continue`.

- [ ] **Step 1: تست failing** — pure functions با settings فیک؛ middleware با fake update (dataclass با message.effective_user ساده) → غیرمجاز: متن ممنوعیت + raise ApplicationHandlerStop؛ مجاز: بدون exception
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی → **Step 4:** PASS → **Step 5: Commit** — `feat: auth middleware with allowlist`

### Task 11: هندلرها، کیبوردها، اپ

**Files:**
- Create: `src/agenttg/telegram/handlers.py`, `src/agenttg/telegram/keyboards.py`, `src/agenttg/telegram/app.py`
- Test: `tests/test_telegram_handlers.py`, `tests/test_telegram_app.py`

**Interfaces:**
- Consumes: همهٔ Taskهای قبلی
- Produces:
  - `keyboards.py`: `def start_keyboard() -> InlineKeyboardMarkup` (۴ tile: 💬 گفتگو→callback `noop:chat`، ⚙️ تنظیمات→`nav:settings`، 🧠 حافظه→`nav:memory`، ❓ کمک→`nav:help`)؛ `def settings_keyboard(voice_mode: str) -> InlineKeyboardMarkup` (سطر toggle «🎙 پاسخ صوتی: خاموش/خودکار» — مقدار فعلی با ✓، callback `set_voice:<mode>`؛ مالک: سطر «🤖 مدل» callback `nav:model`)؛ `def memory_keyboard(facts) -> InlineKeyboardMarkup` (حذف هر fact: `forget:<prefix30>` + ◀ Back `nav:start`)
  - `handlers.py` (منطق خالص، جدا از PTB — الگوی bot.py پروژهٔ Cilla):
    - `async def on_text(deps, chat_id, user_id, text, bot) -> None` — ResponseStreamer.start → `graph.ainvoke({"messages":[("user", text)]}, config={"configurable": {"thread_id": thread_id_for(chat_id)}, "context": {"user_id": user_id}})` — آپدیت‌های streaming از `graph.astream(..., stream_mode="messages")` به streamer.update؛ در پایان streamer.finish؛ **خطای هر provider fallback خورده و باز شکست خورد** → `bot.send_message(chat_id, "⚠️ سرویس موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره امتحان کنید.", reply_markup=retry_kb)`
    - `async def on_new(deps, chat_id)` — `graph.aupdate_state(config={thread_id: thread_id_for(chat_id)}, values=None, as_node=START)` معادل «شروع thread تازه» + پاسخ «🆕 گفتگوی جدید شروع شد»
    - `async def on_memory_view(deps, chat_id, user_id, bot)` / `async def on_forget(deps, callback_data, user_id, bot)`
    - `async def on_settings_toggle(deps, mode, chat_id, user_id, bot)` — ذخیره در state کاربر (dict در deps؛ Plan B به config پایدار منتقل می‌کند) + ویرایش کیبورد
    - `async def on_model_set(deps, model_label, chat_id, bot)` — **admin-only**؛ ساخت مدل جدید و جایگزینی در deps (routing زندهٔ بخش ۴ spec)
  - `app.py`: `def build_application(settings, deps) -> Application` — ثبت `AuthMiddleware`، `CommandHandler("start"|"new"|"memory"|"settings"|"status"|"help"|"model")`، `MessageHandler(TEXT & ~COMMAND, on_text_adapter)`، `CallbackQueryHandler` با `answer` فوری (الگوی ۸.۱ spec)؛ `error_handler` فارسی + `logging.exception`؛ `post_init`: `set_my_commands` (default scope: start,new,memory,voice,status,help — فارسی؛ admin scope: +model) — `voice` placeholder برای Plan B.
  - `main.py`: `async def main()` — load_settings → AsyncSqliteSaver (`from langgraph.checkpoint.sqlite.aio`) با `db.sqlite_path` → `AsyncSqliteStore` (`from langgraph.store.sqlite`) → build_graph → build_application → `run_polling`؛ adapterهای PTB نازک فقط Delegation.

- [ ] **Step 1: تست failing هندلرها** — با FakeBot و deps فیک (graph فیک که در on_text یک message token تولید می‌کند): (a) on_text → حداقل placeholder + finish ثبت شده و محتوای نهایی درست؛ (b) خطای graph → پیام ⚠️ با retry_kb و بدون exception؛ (c) on_model_set با user غیرadmin → «⛔ فقط مالک»؛ (d) on_new → پاسخ 🆕؛ (e) forget → fact حذف از MemoryStore فیک
- [ ] **Step 2:** FAIL → **Step 3:** پیاده‌سازی handlers (منطق خالص)
- [ ] **Step 4: تست failing app/wiring** — build_application با settings فیک → `app.handlers` شامل ≥۷ CommandHandler؛ post_init با FakeBot → set_my_commands یک بار با scope admin صدا شده
- [ ] **Step 5:** FAIL → **Step 6:** پیاده‌سازی app.py + main.py (بدون اجرای polling در تست)
- [ ] **Step 7:** `uv run pytest tests/ -v` → همه PASS؛ `ruff check .` سبز
- [ ] **Step 8: Commit** — `feat: telegram handlers, keyboards, app wiring`

### Task 12: دود تست انتها-به-انتها (نچرال-لنگ، بدون شبکه)

**Files:**
- Create: `tests/test_e2e_core.py`
- Modify: `README.md` (بخش راه‌اندازی: uv، env، run)

**Interfaces:**
- Consumes: کل پلن

- [ ] **Step 1: تست failing e2e** — `load_settings` روی config فیک → `build_graph` با InMemory checkpointer/store + مدل فیک → invoke «سلام» با thread_id → پاسخ؛ سپس `build_application(settings, deps)` بدون شبکه → `app.handlers` غیرخالی. این تست ترکیبِ config→graph→app را قفل می‌کند.
- [ ] **Step 2:** FAIL (اگر wiring جایی شکسته) → **Step 3:** رفع → **Step 4:** `uv run pytest tests/ -v && ruff check .` سبز → **Step 5: Commit** — `test: e2e core wiring + README quickstart`

---

## Self-Review (انجام شد)

1. **پوشش spec:** بخش ۲ (پروسهٔ واحد، polling، SQLite) → Tasks 1,12؛ بخش ۳ (جریان پیام) → Task 11؛ بخش ۴ (routing/middleware/پرسونا/`/model`) → Tasks 2,4,8,11؛ بخش ۵ (حافظه + `/memory` + `/new`) → Tasks 3,8,11؛ بخش ۶-Tier1 (۴ ابزار) → Tasks 5–7; بخش ۸.۱/۸.۲ (button-first، edit-in-place، feedback، خطای فارسی، دستورهای scoped) → Tasks 9–11. صدای/MCP/MiniApp → پلن‌های B–D.
2. **اسکن گام‌ها:** هر گام یک اقدام با نتیجهٔ قابل‌چک دارد؛ بدنه‌ها فقط جایی که تست تعیین‌شان نمی‌کند (resolver، fallback شرایط، streamer).
3. **سازگاری تایپ‌ها:** `thread_id_for`، `MemoryStore`، `Deps`، امضاهای tools در Tasks 3,5–8,11 یکسان‌اند؛ `build_core_tools` در Task 8 معرفی و در Task 11 مصرف می‌شود.
4. **Review Focus:** هر ۵ ریسک به تسک صاحبش گره خورده (۱,۲→T9؛ ۳→T11؛ ۴→T8؛ ۵→T5).
5. **تناسب حجم:** پلن ~۶۰۰ خط در برابر spec ~۲۷۰ خط — قابل قبول برای ۱۲ تسک TDD.
