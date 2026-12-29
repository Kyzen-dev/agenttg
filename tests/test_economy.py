"""Credits, Stars packages and one-time welcome trial."""
from types import SimpleNamespace

from agenttg.economy import PACKAGES, WELCOME_CREDITS, CreditStore
from agenttg.telegram.economy_handlers import (
    answer_pre_checkout,
    apply_successful_payment,
    on_balance,
    on_buy,
    send_package_invoice,
)
from tests.test_telegram_handlers import make_deps


async def _store(tmp_path):
    store = CreditStore(tmp_path / "credits.db")
    await store.setup()
    return store


async def test_welcome_spend_and_refund(tmp_path):
    store = await _store(tmp_path)
    assert await store.balance(1) == 0
    assert await store.ensure_welcome(1) == WELCOME_CREDITS
    assert await store.ensure_welcome(1) == WELCOME_CREDITS  # one-time

    assert await store.spend(1, 1, "image") is True
    assert await store.balance(1) == WELCOME_CREDITS - 1
    assert await store.spend(1, 99, "image") is False
    await store.add(1, 1, "refund:image")
    assert await store.balance(1) == WELCOME_CREDITS


async def test_balance_and_buy_text(settings, tmp_path):
    deps = make_deps(settings)
    deps.credits = await _store(tmp_path)
    await deps.credits.ensure_welcome(111)
    text = await on_balance(deps, 111)
    assert "اعتبار" in text
    assert "۳" in text
    assert "هدیهٔ شروع" in text
    buy_text, markup = await on_buy(deps, 111)
    assert "Stars" in buy_text
    assert "بستهٔ شروع" in buy_text
    assert "کد تخفیف" in buy_text and "کد هدیه" in buy_text
    assert "تومان" in buy_text
    assert len(markup.inline_keyboard) == len(PACKAGES) + 1  # بسته‌ها + دکمهٔ بازگشت


async def test_invoice_and_precheckout(settings, tmp_path):
    deps = make_deps(settings)
    deps.credits = await _store(tmp_path)

    class FakeBot:
        def __init__(self):
            self.kwargs = None

        async def send_invoice(self, **kwargs):
            self.kwargs = kwargs

    bot = FakeBot()
    assert await send_package_invoice(bot, 1, "starter") is True
    assert bot.kwargs["currency"] == "XTR"
    assert bot.kwargs["payload"] == "credits:starter"
    assert bot.kwargs["provider_token"] == ""

    class Query:
        def __init__(self, payload):
            self.invoice_payload = payload
            self.answer_args = None

        async def answer(self, **kwargs):
            self.answer_args = kwargs

    ok = Query("credits:starter")
    await answer_pre_checkout(ok)
    assert ok.answer_args == {"ok": True}
    bad = Query("nope")
    await answer_pre_checkout(bad)
    assert bad.answer_args["ok"] is False


async def test_successful_payment_credits(settings, tmp_path):
    deps = make_deps(settings)
    deps.credits = await _store(tmp_path)
    payment = SimpleNamespace(invoice_payload="credits:plus")
    text = await apply_successful_payment(deps, 111, payment)
    assert "پرداخت" in text
    assert await deps.credits.balance(111) == PACKAGES["plus"]["credits"]
