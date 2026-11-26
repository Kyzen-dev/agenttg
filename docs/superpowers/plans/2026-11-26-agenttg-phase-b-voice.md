# پلن فاز B — خط لولهٔ صوتی AgentTg

> اجرای inline (ادامهٔ فاز A). Spec: بخش ۷ (صوت) و ۸.۲ (UX ویس). پیش‌نیاز: فاز A کامل (66/66).

**Goal:** ویس کاربر → رونویسی نمایش‌داده‌شده → پاسخ agent؛ پاسخ صوتی فارسی با Cilla در سه حالت off/on/auto.

## Global Constraints (افزوده به فاز A)
- Cilla سرویس جداست: فقط HTTP (`CILLA_API_BASE`)؛ هیچ import از کد Cilla
- خروجی TTS کوتاه (≤۶۰۰ کاراکتر، مرز جمله)؛ متن کامل همیشه در پیام متنی می‌ماند
- سرویس صوتی down → پیام فارسی «🎙 سرویس صوتی در دسترس نیست…» و ادامهٔ مسیر متنی بدون کرش
- WAV→OGG Opus با ffmpeg؛ نبود ffmpeg → fallback ارسال audio (نه voice) + لاگ

## Tasks

### Task B1: CillaVoiceClient + تست‌های httpx mock
- `src/agenttg/voice/cilla.py`: `class CillaVoiceClient(base_url, client_factory=httpx.AsyncClient)`:
  - `async transcribe(path: Path) -> str` — POST `{base}/api/stt` multipart `file` → json["text"]؛ خطای شبکه/۵۰۳ → `VoiceUnavailableError`
  - `async synthesize(text, model="lite", voice="parisa.wav") -> bytes` — POST `{base}/api/tts/stream` form(text, model, voice) → wav bytes؛ خطا → `VoiceUnavailableError`
  - `async status() -> dict`
- تست: respx موفقیت/خطا برای هر سه

### Task B2: آماده‌سازی متن گفتاری + تبدیل صدا
- `src/agenttg/voice/spoken.py`: `prepare_spoken_text(text, max_chars=600) -> str` — حذف markdown/لینک/ایموجی/لاتین، برش در مرز جمله
- `src/agenttg/voice/audio.py`: `async wav_to_ogg(wav: bytes, ffmpeg="ffmpeg", runner=None) -> bytes | None` — None یعنی ffmpeg نیست
- تست: markdown/لاتین/طول؛ runner فیک برای ffmpeg

### Task B3: هندلر ویس + حالت‌ها + `/voice`
- `src/agenttg/telegram/voice_handlers.py`: `async on_voice(deps, chat_id, user_id, audio_path, bot) -> None` — رونویسی → نمایش → `on_text` (که حالا `final_text | None` برمی‌گرداند) → در صورت نیاز TTS+send_voice
- تغییر `handlers.on_text` → بازگرداندن `str | None`
- `app.py`: MessageHandler(filters.VOICE | filters.AUDIO) → دانلود فایل به `data/tmp/` → on_voice؛ `/voice off|on|auto` command
- تست: auto+ویس → send_voice؛ off → بدون صدا؛ on → صدا؛ Cilla down → پیام فارسی و پاسخ متنی سالم

### Task B4: گیت کیفیت STT (بنچمارک)
- `scripts/benchmark_stt.py`: ورودی پوشهٔ نمونه‌های ویس (+مرجع اختیاری `.txt` کنار هر فایل)؛ موتورها: `cilla` (HTTP) و `fw` (faster-whisper large-v3-turbo int8 روی CPU)؛ خروجی RTF + CER (jiwer) در `docs/stt-benchmark.json` و جدول چاپی
- نصب اختیاری: `uv pip install faster-whisper jiwer` (گروه voice، جدا از deps اصلی)
- اجرای واقعی روی نمونه‌های مالک انجام و نتیجه در ledger ثبت شود؛ اگر نمونه/وزن در دسترس نبود → مستندسازی اجرای دستی توسط مالک

## Interfaces مصرف‌شده در فازهای بعد
- `CillaVoiceClient` (B1) و `prepare_spoken_text` (B2) در فاز D (Mini App voice settings) استفاده می‌شوند
