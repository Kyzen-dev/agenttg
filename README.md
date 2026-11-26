# AgentTg — دستیار هوشمند تلگرام

ربات تلگرامی مبتنی بر **LangGraph** با چت چندنوبتهٔ فارسی (streaming)، routing چندمدلی (OpenAI / Anthropic / Gemini / OpenAI-compatible)، حافظهٔ کوتاه‌مدت و بلندمدت، ابزارهای وب و صوت فارسی (سرویس Cilla).

## راه‌اندازی سریع (ویندوز)

```powershell
uv sync
copy .env.example .env       # توکن‌ها را پر کنید (BOT_TOKEN، کلیدهای provider)
copy config.example.yaml config.yaml
$env:BOT_TOKEN="123:ABC"     # یا از .env خوانده شود
uv run python -m agenttg.main
```

- `config.yaml` تنها فایل پیکربندی هر نمونه است (مدل‌ها، پرسونا، لیست سفید کاربران، سرویس صوتی).
- در صورت قفل‌شدن فایل‌های اجرایی توسط sync آنتی‌ویروس/OneDrive، محیط مجازی را خارج از Documents بسازید:
  `$env:UV_PROJECT_ENVIRONMENT="C:\venvs\agenttg"; uv sync`

## تست و lint

```powershell
uv run python -m pytest tests/ -q
ruff check .
```

## معماری (فاز A)

```
Telegram → PTB (polling) → Auth (allowlist) → LangGraph create_agent
   ├─ checkpointer: SQLite (حافظهٔ مکالمه، thread per chat)
   ├─ store: SQLite (حافظهٔ بلندمدت per-user + remember/forget)
   ├─ middleware: خلاصه‌سازی تاریخچه + تزریق حافظه به system prompt
   └─ tools: current_datetime(شمسی) · web_search(Tavily→DDG) · fetch_url
پاسخ: ResponseStreamer — edit-in-place، throttle ۲s، شکستن ۴۰۹۶ کاراکتر
```

- طراحی کامل: `docs/superpowers/specs/2026-11-26-agenttg-design.md`
- پلن‌ها: `docs/superpowers/plans/`
- فازهای بعدی: B صوت · C MCP/telegram-actions · D UX/Mini App
