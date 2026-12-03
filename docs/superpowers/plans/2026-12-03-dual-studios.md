# Dual Studios Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`).

**Goal:** دو استودیوی جدا و حرفهای صدا و تصویر در تلگرام با تنظیمات واقعی و بازتولید.

**Architecture:** state مستقل در Deps.user_state، keyboardهای مجزا `vstudio:*` و `istudio:*`، هندلرهای async خالص، ImageClient با multiple images.

**Tech Stack:** Python 3.11+, PTB 22, Cilla HTTP, HyperAPI images, pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-dual-studios-design.md`

## Global Constraints
- تست قبل از کد و commit جدا؛ تستها آفلاین.
- callback namespaceها `vstudio:*` و `istudio:*`؛ namespace قدیمی `studio:*` باقی میماند.
- تمام متنها فارسی استاندارد + ZWNJ.
- ImageClient: `generate(prompt, model, size, n) -> list[bytes]`.
- سرورها/zero secrets در git.

## Review Focus
1. arbeidگر بدون دستور فقط با دکمه و متن خروجی بگیرد → تست pending.
2. تنظیمات استودیو بین کاربران مخلوط نشود → تست state isolation.
3. n=2 واقعاً دو عکس ارسال کند → تست multi-photo.
4. مدل/صدای لوکال نامعتبر خطای فارسی دهد → تست validation.
5. دکمهها dead-end نباشند → تست وجود back در keyboard.

### Task 1: Voice Studio
- Create `src/agenttg/telegram/voice_studio_handlers.py`, `tests/test_voice_studio.py`
- `voice_studio_state(deps, uid) -> dict`, `voice_studio_text(state) -> str`, `voice_studio_keyboard(state) -> InlineKeyboardMarkup`
- `async on_voice_studio(deps, uid, chat_id, bot)`, `async on_voice_studio_set(deps, uid, key, bot)`, `async on_voice_studio_generate(deps, uid, bot)`, `async on_voice_studio_stt(deps, uid, bot)`
- State: model mini/lite, voice parisa/voice1/voice2, last_text; STT prompt sets awaiting_stt_text; TTS prompt sets awaiting_tts with state settings.
- Test cycles + keyboard + prompt state + isolation.

### Task 2: Prompt Engineer
- Create `src/agenttg/images/prompt_engineering.py`, `tests/test_prompt_engineering.py`
- `async def engineer_image_prompt(raw: str, *, genre: str, light: str, aspect: str, llm=None) -> str`
- Uses `build_utility_model` with a strict system prompt; output must include subject, composition, lighting, lens, palette, quality constraints; fallback deterministic template on LLM error/empty; max 600 chars.
- Test weak prompt gets rich output, LLM failure returns fallback containing original text, output never empty.

### Task 3: Image Studio advanced
- Modify `src/agenttg/images/client.py`, `src/agenttg/telegram/image_handlers.py`
- Create `tests/test_image_studio_advanced.py`
- `ImageClient.generate(..., n: int = 1) -> list[bytes]`; `on_image(..., n: int = 1)` sends n photos, using `engineer_image_prompt` when `engineer=True`.
- New `istudio_keyboard` / `istudio_text` / `on_istudio_set` / `on_istudio_generate` with n=1..4.
- Test n=2 sends two photos; n clamp; prefs used; engineer flag true.

### Task 4: Wiring
- Modify `telegram/keyboards.py`, `telegram/app.py`, `README.md`, `AGENTS.md`
- Add top-level buttons 🎙 استودیوی صدا / 🎬 استودیوی تصویر, commands `/voicestudio` and `/studio` (studio already exists).
- Callback handlers for both namespaces; no duplicate branches.
- Test commands registered and callbacks update state.

### Task 5: Smoke + docs
- Create `tests/test_dual_studios_smoke.py`
- Full suite green, ruff green; update QA_AUDIT count.
