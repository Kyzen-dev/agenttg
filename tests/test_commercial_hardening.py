"""Commercial-readiness hardening regression tests.

Covers: inline username hint, pre-checkout amount/currency validation, payment
idempotency, admin cancel escape, input size guards, unexpected voice/TTS error
refunds, and webapp rate/refund safety.
"""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from agenttg.economy import PACKAGES
from agenttg.telegram import app as app_module
from agenttg.telegram import tts_handlers, voice_handlers
from agenttg.telegram.admin_handlers import clear_admin_pending, handle_admin_text
from agenttg.telegram.economy_handlers import answer_pre_checkout, apply_successful_payment
from agenttg.telegram.inline_handlers import on_inline_query
from agenttg.webapp.api import create_webapp
from tests.test_inline_hardening import InlineBot, _query
from tests.test_telegram_handlers import FakeBot, make_deps
from tests.test_webapp_security import make_init_data


class FakeCredits:
    def __init__(self):
        self.spent = []
        self.refunds = []

    async def spend(self, user_id, amount, reason):
        self.spent.append((user_id, amount, reason))
        return True

    async def add(self, user_id, amount, reason):
        self.refunds.append((user_id, amount, reason))
        return 1


async def test_inline_empty_query_uses_actual_bot_username(settings):
    deps = make_deps(settings)
    bot = InlineBot()
    bot.username = "custom_helper_bot"
    await on_inline_query(deps, _query(""), bot)
    _, results, _ = bot.answered
    hint = next(r for r in results if r.title == "راهنمای استفاده")
    text = hint.input_message_content.message_text
    assert "@custom_helper_bot" in text
    assert "FjAgentbot" not in text


async def test_pre_checkout_rejects_wrong_amount_and_currency(settings):
    class Query:
        def __init__(self, payload, currency="XTR", total_amount=None):
            self.invoice_payload = payload
            self.currency = currency
            self.total_amount = total_amount
            self.answer_args = None

        async def answer(self, **kwargs):
            self.answer_args = kwargs

    ok = Query("credits:starter", total_amount=PACKAGES["starter"]["stars"])
    await answer_pre_checkout(ok)
    assert ok.answer_args == {"ok": True}

    wrong_amount = Query("credits:starter", total_amount=PACKAGES["starter"]["stars"] + 1)
    await answer_pre_checkout(wrong_amount)
    assert wrong_amount.answer_args["ok"] is False

    wrong_currency = Query(
        "credits:starter", currency="USD", total_amount=PACKAGES["starter"]["stars"]
    )
    await answer_pre_checkout(wrong_currency)
    assert wrong_currency.answer_args["ok"] is False


async def test_successful_payment_is_idempotent(settings, tmp_path):
    from agenttg.economy import CreditStore

    deps = make_deps(settings)
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    deps.credits = store
    payment = SimpleNamespace(
        invoice_payload="credits:starter",
        telegram_payment_charge_id="charge-123",
    )
    await apply_successful_payment(deps, 222, payment)
    second = await apply_successful_payment(deps, 222, payment)
    assert "قبلاً ثبت شده" in second
    assert await store.balance(222) == PACKAGES["starter"]["credits"]


async def test_admin_pending_text_can_be_cancelled(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    deps.user_state[111] = {"awaiting_admin_wipe": True}
    reply = await handle_admin_text(deps, bot, 111, 111, "لغو")
    assert reply is not None and "لغو" in reply
    assert "awaiting_admin_wipe" not in deps.user_state[111]
    assert bot.sent == []

    deps.user_state[111] = {"awaiting_admin_grant": True, "awaiting_tts": True}
    clear_admin_pending(deps, 111)
    assert "awaiting_admin_grant" not in deps.user_state[111]
    assert "awaiting_tts" in deps.user_state[111]


async def test_cancel_command_clears_pending_flags(settings):
    deps = make_deps(settings)
    deps.user_state[111] = {
        "awaiting_tts": True,
        "awaiting_image": True,
        "awaiting_admin_broadcast": True,
    }
    sent = []

    class Msg:
        async def reply_text(self, text, **kw):
            sent.append((text, kw))

    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=111),
        effective_chat=SimpleNamespace(id=111, type="private"),
        effective_message=Msg(),
        message=Msg(),
    )
    await app_module._cmd_cancel(update, SimpleNamespace(bot_data={"deps": deps}))
    assert sent and "لغو" in sent[-1][0]
    assert deps.user_state[111] == {}


async def test_on_voice_size_guard_blocks_download(settings, monkeypatch):
    deps = make_deps(settings)
    called = []

    async def fake_on_voice(*args, **kwargs):
        called.append(args)

    monkeypatch.setattr(voice_handlers, "on_voice", fake_on_voice)

    class Msg:
        def __init__(self):
            self.sent = []
            self.voice = SimpleNamespace(
                file_id="voice-1",
                file_size=app_module.MAX_AUDIO_BYTES + 1,
                get_file=self._boom,
            )
            self.audio = None
            self.caption = None

        async def _boom(self):
            raise AssertionError("get_file must not be called for oversized audio")

        async def reply_text(self, text, **kw):
            self.sent.append(text)

    msg = Msg()
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=111, type="private"),
        effective_user=SimpleNamespace(id=111),
        message=msg,
        effective_message=msg,
    )
    await app_module._on_voice(update, SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot()))
    assert called == []
    assert msg.sent and "حجم فایل صوتی" in msg.sent[0]


async def test_on_photo_edit_size_guard_blocks_download(settings, monkeypatch):
    deps = make_deps(settings)
    deps.user_state[111] = {"awaiting_image_edit": True}
    called = []

    async def fake_edit(*args, **kwargs):
        called.append(args)

    monkeypatch.setattr(app_module, "on_image_edit", fake_edit)

    class Msg:
        def __init__(self):
            self.sent = []
            self.photo = [
                SimpleNamespace(
                    file_id="photo-1",
                    file_size=app_module.MAX_PHOTO_BYTES + 1,
                    get_file=self._boom,
                )
            ]
            self.caption = None

        async def _boom(self):
            raise AssertionError("get_file must not be called for oversized photo")

        async def reply_text(self, text, **kw):
            self.sent.append(text)

    msg = Msg()
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=111, type="private"),
        effective_user=SimpleNamespace(id=111),
        message=msg,
        effective_message=msg,
    )
    await app_module._on_photo(update, SimpleNamespace(bot_data={"deps": deps}, bot=FakeBot()))
    assert called == []
    assert msg.sent and "حجم عکس" in msg.sent[0]
    assert "awaiting_image_edit" not in deps.user_state[111]


async def test_voice_unexpected_error_refunds_credit(settings, monkeypatch):
    class BrokenCilla:
        def __init__(self, base_url):
            pass

        async def transcribe(self, path):
            raise RuntimeError("unexpected cilla failure")

    monkeypatch.setattr(voice_handlers, "CillaVoiceClient", BrokenCilla)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    bot = FakeBot()
    await voice_handlers.on_voice(deps, 111, 222, "voice.ogg", bot)
    assert deps.credits.refunds == [(222, 1, "refund:stt")]
    assert any("در دسترس نیست" in t for _, t, _ in bot.sent)


async def test_tts_unexpected_error_refunds_and_is_friendly(settings, monkeypatch):
    class BrokenCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            raise RuntimeError("unexpected cilla failure")

    monkeypatch.setattr(tts_handlers, "CillaVoiceClient", BrokenCilla)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    bot = FakeBot()
    await tts_handlers.on_tts(deps, 222, 222, "سلام دنیا", "mini", "parisa.wav", bot)
    assert deps.credits.refunds == [(222, 1, "refund:tts_error")]
    assert any("خطای غیرمنتظره" in t for t, _ in bot.edits)


async def test_webapp_tts_unexpected_error_refunds_and_returns_503(settings, monkeypatch):
    class BrokenCilla:
        def __init__(self, base_url):
            pass

        async def synthesize(self, text, model="lite", voice="parisa.wav"):
            raise RuntimeError("unexpected cilla failure")

    monkeypatch.setattr("agenttg.webapp.api.CillaVoiceClient", BrokenCilla)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    client = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=222, token="123:ABC")}
    r = client.post(
        "/api/webapp/tts",
        json={"text": "سلام دنیا", "model": "mini", "voice": "parisa.wav"},
        headers=headers,
    )
    assert r.status_code == 503
    assert deps.credits.refunds == [(222, 1, "refund:webapp_tts")]


async def test_webapp_add_memory_rate_limited(settings, monkeypatch):
    deps = make_deps(settings)
    calls = {"n": 0}

    def deny(user_id):
        calls["n"] += 1
        return False, 42

    monkeypatch.setattr(deps.rate_limiter, "check", deny)
    client = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=222, token="123:ABC")}
    r = client.post("/api/webapp/memories", json={"text": "یک خاطره"}, headers=headers)
    assert r.status_code == 429
    assert "42" in r.json()["detail"]
    assert calls["n"] == 1
