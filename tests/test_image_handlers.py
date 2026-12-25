
from agenttg.images.client import ImageError
from agenttg.telegram.image_handlers import on_image, on_image_edit, send_image_asset
from tests.test_telegram_handlers import FakeBot, make_deps


class FakeCredits:
    def __init__(self, balance=3):
        self.balance = balance
        self.spent = []
        self.refunds = []

    async def spend(self, user_id, amount, reason):
        if self.balance < amount:
            return False
        self.balance -= amount
        self.spent.append((user_id, amount, reason))
        return True

    async def add(self, user_id, amount, reason):
        self.balance += amount
        self.refunds.append((user_id, amount, reason))


async def test_image_command_success(settings, tmp_path, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            return b"PNG-BYTES"

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "a blue kite", bot)
    assert any("🎬" in (caption or "") for _, _, caption in bot.photos)


async def test_image_command_missing_text(settings):
    deps = make_deps(settings)
    bot = FakeBot()
    await on_image(deps, 111, 111, "", bot)
    assert any("🎬" in t for _, t, _ in bot.sent)


async def test_send_image_asset_reads_gallery_file(settings, tmp_path):
    path = tmp_path / "pic.png"
    path.write_bytes(b"PNGDATA")

    class Assets:
        async def get(self, user_id, asset_id):
            assert (user_id, asset_id) == (111, "a1")
            return {"path": str(path), "prompt": "گربهٔ نارنجی"}

    deps = make_deps(settings)
    deps.image_assets = Assets()
    bot = FakeBot()
    bot.photos = []
    ok = await send_image_asset(deps, 111, 111, "a1", bot)
    assert ok is True
    assert len(bot.photos) == 1


async def test_image_command_generates_multiple_images_sequentially(settings, monkeypatch):
    calls = []

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            calls.append(size)
            return [f"PNG{len(calls)}".encode()]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    bot = FakeBot()
    bot.photos = []
    await on_image(deps, 222, 10, "a blue kite", bot, aspect="4:5", n=2)
    assert calls == ["1024x1536", "1024x1536"]
    assert len(bot.photos) == 2
    assert deps.credits.balance == 2
    assert deps.credits.refunds == []


async def test_image_command_partial_failure_delivers_available_and_keeps_charge(settings, monkeypatch):
    calls = 0

    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ImageError("سرویس تصویر موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن.")
            return [b"PNG1"]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    bot = FakeBot()
    bot.photos = []
    await on_image(deps, 222, 10, "a blue kite", bot, n=2)
    assert len(bot.photos) == 1
    assert deps.credits.balance == 2
    assert deps.credits.refunds == []
    assert any("1 از 2" in text for text, _ in bot.edits)


async def test_image_command_total_failure_refunds_credit_once(settings, monkeypatch):
    class FakeImages:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model="gpt-image-2.5", size="512x512"):
            raise ImageError("اعتبار سرویس تصویر کافی نیست؛ لطفاً کمی بعد دوباره تلاش کن.")

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    bot = FakeBot()
    bot.photos = []
    await on_image(deps, 222, 10, "a blue kite", bot, n=2)
    assert bot.photos == []
    assert deps.credits.balance == 3
    assert deps.credits.refunds == [(222, 1, "refund:image")]
    assert any("اعتبار سرویس تصویر" in text for text, _ in bot.edits)


async def test_image_edit_multiple_images_sequential_and_refund_on_failure(settings, monkeypatch):
    calls = []

    class FakeImages:
        def __init__(self, settings):
            pass

        async def edit(self, image, prompt, model="gpt-image-2.5", size="512x512"):
            calls.append(size)
            return [f"E{len(calls)}".encode()]

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", FakeImages)
    deps = make_deps(settings)
    deps.credits = FakeCredits()
    deps.user_state[222] = {
        "studio": {"genre": "cinematic", "light": "golden", "aspect": "3:4", "n": 2, "enhance": False}
    }
    bot = FakeBot()
    bot.photos = []
    await on_image_edit(deps, 222, 10, b"PNGDATA", "تبدیل به نئون", bot)
    assert calls == ["1024x1536", "1024x1536"]
    assert len(bot.photos) == 2
    assert deps.credits.balance == 2
    assert deps.credits.refunds == []

    class BrokenImages:
        def __init__(self, settings):
            pass

        async def edit(self, image, prompt, model="gpt-image-2.5", size="512x512"):
            raise ImageError("سرویس تصویر موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن.")

    monkeypatch.setattr("agenttg.telegram.image_handlers.ImageClient", BrokenImages)
    deps.credits = FakeCredits()
    bot2 = FakeBot()
    bot2.photos = []
    await on_image_edit(deps, 222, 10, b"PNGDATA", "تبدیل به نئون", bot2)
    assert bot2.photos == []
    assert deps.credits.balance == 3
    assert deps.credits.refunds == [(222, 1, "refund:image_edit")]
