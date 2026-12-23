
from agenttg.telegram.progress import ProgressCard
from tests.test_telegram_handlers import FakeBot, make_deps


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


async def test_progress_edits_in_place_with_throttle(settings, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("agenttg.telegram.progress.time.monotonic", clock)
    deps = make_deps(settings)
    bot = FakeBot()
    card = await ProgressCard.start(deps, 111, 111, bot, "🎨 ساخت تصویر", "upload_photo")
    assert bot.sent[0][1].startswith("🎨")
    await card.stage("تقویت پرامپت")
    assert len(bot.edits) == 0  # خیلی زود — throttle
    clock.t += 2.1
    await card.tick()
    assert "تقویت پرامپت" in bot.edits[-1][0]


async def test_progress_finish_and_error(settings, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("agenttg.telegram.progress.time.monotonic", clock)
    deps = make_deps(settings)
    bot = FakeBot()
    card = await ProgressCard.start(deps, 111, 111, bot, "🎙 ساخت صدا", "record_voice")
    clock.t += 2
    await card.done("✅ انجام شد")
    assert "✅" in bot.edits[-1][0]

    card2 = await ProgressCard.start(deps, 222, 222, bot, "🖼 ویرایش", "upload_photo")
    clock.t += 2
    await card2.failed("⚠️ خطا")
    assert "⚠️" in bot.edits[-1][0]


async def test_progress_keeps_ticking_after_first_update(settings, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("agenttg.telegram.progress.time.monotonic", clock)
    deps = make_deps(settings)
    bot = FakeBot()
    card = await ProgressCard.start(deps, 111, 111, bot, "🎬 ساخت تصویر", "upload_photo")
    await card.stage("در حال ساخت", 2)
    clock.t += 2.1
    await card.tick()
    assert "2 ثانیه" in bot.edits[-1][0]
    clock.t += 2.1
    await card.tick()  # بدون تغییر مرحله هم زمان و نوار باید ادامه پیدا کند
    assert len(bot.edits) == 2
    assert "4 ثانیه" in bot.edits[-1][0]
    await card.finish("پایان")


async def test_cancel_flag_is_per_user(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    card = await ProgressCard.start(deps, 111, 111, bot, "🎨", "upload_photo")
    assert card.cancelled() is False
    deps.user_state[111]["jobs"][card.job_id]["cancelled"] = True
    assert card.cancelled() is True
