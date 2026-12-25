"""Telegram image handlers + cinematic image studio."""
from __future__ import annotations

import asyncio
import logging
import random
from io import BytesIO
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.images.client import ImageClient, ImageError
from agenttg.images.prompt_engineering import engineer_image_prompt
from agenttg.telegram.keyboards import back_row
from agenttg.telegram.progress import ProgressCard

logger = logging.getLogger(__name__)

GENRES = [
    "cinematic", "anime", "product", "minimal", "oil-painting", "watercolor",
    "3d-render", "portrait-photo", "fantasy", "neon-punk", "pixel-art", "comic",
]
GENRE_FA = {
    "cinematic": "سینمایی", "anime": "انیمه", "product": "محصول", "minimal": "مینیمال",
    "oil-painting": "نقاشی رنگ‌روغن", "watercolor": "آبرنگ", "3d-render": "رندر سه‌بعدی",
    "portrait-photo": "عکاسی پرتره", "fantasy": "فانتزی", "neon-punk": "نئون‌پانک",
    "pixel-art": "پیکسل‌آرت", "comic": "کمیک",
}
LIGHTS = ["golden", "neon", "moody", "natural", "studio", "sunset", "night"]
LIGHT_FA = {
    "golden": "نور طلایی", "neon": "نئون", "moody": "نور دراماتیک",
    "natural": "نور طبیعی", "studio": "نور استودیویی", "sunset": "غروب آفتاب",
    "night": "نور شبانه",
}
ASPECTS = ["1:1", "9:16", "16:9", "4:5", "3:4"]
# gpt-image only accepts the three standard OpenAI sizes; portrait aspects map to 1024x1536.
SIZES = {
    "1:1": "1024x1024", "9:16": "1024x1536", "16:9": "1536x1024",
    "4:5": "1024x1536", "3:4": "1024x1536",
}
DEFAULT_STUDIO = {"genre": "cinematic", "light": "golden", "aspect": "1:1", "n": 1, "enhance": True}


def _state(deps: Deps, user_id: int) -> dict:
    st = deps.user_state.setdefault(user_id, {})
    st.setdefault("studio", dict(DEFAULT_STUDIO))
    st.setdefault("image_studio", st["studio"])
    return st


def _studio(s: dict) -> dict:
    return {**DEFAULT_STUDIO, **s}


def studio_text(state: dict) -> str:
    s = _studio(state["studio"])
    enhance = "روشن ✓" if s.get("enhance", True) else "خاموش"
    return (
        "🎬 استودیوی تصویر\n\n"
        f"🎨 سبک: {GENRE_FA[s['genre']]}\n"
        f"💡 نورپردازی: {LIGHT_FA[s['light']]}\n"
        f"📐 نسبت تصویر: {s['aspect']} · 🔢 تعداد: {s['n']}\n"
        f"✨ بهبود پرامپت: {enhance}\n\n"
        "سبک، نور و نسبت را با دکمه انتخاب کن، «بساز» را بزن و فقط توصیفت را بنویس؛ "
        "یا عکست را برای ویرایش/بازطراحی بفرست."
    )


def istudio_text(state: dict) -> str:
    return studio_text({"studio": state})


def studio_keyboard(state: dict) -> InlineKeyboardMarkup:
    s = _studio(state["studio"])
    enhance = "روشن ✓" if s.get("enhance", True) else "خاموش"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎬 بساز", callback_data="istudio:generate")],
            [
                InlineKeyboardButton(f"🎨 سبک: {GENRE_FA[s['genre']]}", callback_data="istudio:pick:genre"),
                InlineKeyboardButton(f"💡 نور: {LIGHT_FA[s['light']]}", callback_data="istudio:pick:light"),
            ],
            [
                InlineKeyboardButton(f"📐 نسبت: {s['aspect']}", callback_data="istudio:pick:aspect"),
                InlineKeyboardButton(f"🔢 تعداد: {s['n']}", callback_data="istudio:pick:n"),
            ],
            [InlineKeyboardButton(f"✨ بهبود پرامپت: {enhance}", callback_data="istudio:enhance")],
            [
                InlineKeyboardButton("🎲 سورپرایز من", callback_data="istudio:surprise"),
                InlineKeyboardButton("🖼 گالری من", callback_data="imgallery:open"),
            ],
            [InlineKeyboardButton("🖼 ویرایش عکس من", callback_data="istudio:edit")],
            [InlineKeyboardButton("🎭 بازطراحی عکس با سبک منتخب", callback_data="istudio:styletransfer")],
            [InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")],
        ]
    )


def istudio_keyboard(state: dict) -> InlineKeyboardMarkup:
    return studio_keyboard({"studio": state})


async def on_studio(deps: Deps, user_id: int, chat_id: int, bot) -> None:
    state = _state(deps, user_id)
    await bot.send_message(chat_id, studio_text(state), reply_markup=studio_keyboard(state))


def _apply_studio_set(studio: dict, key: str, value: str | None = None) -> None:
    if key in ("n", "istudio:n"):
        studio["n"] = studio.get("n", 1) % 4 + 1
    elif key == "genre":
        studio["genre"] = GENRES[(GENRES.index(studio["genre"]) + 1) % len(GENRES)]
    elif key == "light":
        studio["light"] = LIGHTS[(LIGHTS.index(studio["light"]) + 1) % len(LIGHTS)]
    elif key == "aspect":
        studio["aspect"] = ASPECTS[(ASPECTS.index(studio["aspect"]) + 1) % len(ASPECTS)]
    elif key == "enhance":
        studio["enhance"] = not studio.get("enhance", True)
    elif key == "surprise":
        studio["genre"] = random.choice(GENRES)
        studio["light"] = random.choice(LIGHTS)
        studio["aspect"] = random.choice(ASPECTS)
    elif key.startswith("set:"):
        parts = key.split(":", 2)
        if len(parts) == 3:
            field, value = parts[1], parts[2]
            if field == "genre" and value in GENRES:
                studio["genre"] = value
            elif field == "light" and value in LIGHTS:
                studio["light"] = value
            elif field == "aspect" and value in ASPECTS:
                studio["aspect"] = value
            elif field == "n":
                try:
                    studio["n"] = max(1, min(4, int(value)))
                except ValueError:
                    pass
    elif value in GENRES + LIGHTS + ASPECTS:
        if value in GENRES:
            studio["genre"] = value
        elif value in LIGHTS:
            studio["light"] = value
        else:
            studio["aspect"] = value


async def on_studio_set(deps: Deps, user_id: int, key: str, value: str | None, bot) -> None:
    state = _state(deps, user_id)
    studio = state["studio"]
    _apply_studio_set(studio, key, value)
    state["image_studio"] = studio


async def on_istudio_set(deps: Deps, user_id: int, key: str, bot) -> None:
    state = deps.user_state.setdefault(user_id, {})
    studio = state.get("studio") or state.get("image_studio") or dict(DEFAULT_STUDIO)
    _apply_studio_set(studio, key, None)
    state["studio"] = studio
    state["image_studio"] = studio


async def on_studio_generate(deps: Deps, user_id: int, bot) -> None:
    state = _state(deps, user_id)
    state["awaiting_image"] = True
    state.pop("awaiting_tts", None)
    state["image_engineered"] = bool(_studio(state["studio"]).get("enhance", True))


async def on_istudio_generate(deps: Deps, user_id: int, bot) -> None:
    await on_studio_generate(deps, user_id, bot)


def _enhance(prompt: str, genre: str, light: str) -> str:
    return f"{prompt.strip()} — {GENRE_FA[genre]}، {LIGHT_FA[light]}، جزئیات بالا، ترکیب حرفه ای"


async def _enhance_prompt(prompt: str, genre: str, light: str, aspect: str, settings) -> str:
    engineered = await engineer_image_prompt(prompt, genre=genre, light=light, aspect=aspect, settings=settings)
    return engineered or _enhance(prompt, genre, light)


async def on_image_edit_request(deps: Deps, user_id: int, bot) -> None:
    state = deps.user_state.setdefault(user_id, {})
    state.pop("image_edit_preset", None)
    state["awaiting_image_edit"] = True


async def on_istudio_styletransfer(deps: Deps, user_id: int) -> None:
    """بازطراحی عکس ورودی با سبک/نور منتخب استودیو (بدون نیاز به نوشتن کپشن)."""
    state = _state(deps, user_id)
    studio = state["studio"]
    state["awaiting_image_edit"] = True
    state.pop("awaiting_tts", None)
    state.pop("awaiting_image", None)
    state["image_edit_preset"] = (
        f"Restyle this photo into a {studio['genre']} style image with "
        f"{studio['light']} lighting; keep the original subject and composition unchanged."
    )


_PICKERS: dict[str, tuple[str, list[str], dict[str, str]]] = {
    "genre": ("🎨 سبک تصویر", GENRES, GENRE_FA),
    "light": ("💡 نورپردازی", LIGHTS, LIGHT_FA),
    "aspect": ("📐 نسبت تصویر", ASPECTS, {}),
    "n": ("🔢 تعداد تصاویر", ["1", "2", "3", "4"], {}),
}


def picker_text(field: str) -> str:
    title = _PICKERS.get(field, ("انتخاب", [], {}))[0]
    return f"{title}\n\nیکی را انتخاب کن:"


def picker_keyboard(studio: dict, field: str) -> InlineKeyboardMarkup:
    s = _studio(studio)
    _, values, labels = _PICKERS.get(field, ("انتخاب", [], {}))
    current = {
        "genre": s["genre"],
        "light": s["light"],
        "aspect": s["aspect"],
        "n": str(s["n"]),
    }.get(field, "")
    rows: list[list[InlineKeyboardButton]] = []
    per_row = 4 if field == "n" else 2
    for i in range(0, len(values), per_row):
        row = []
        for value in values[i : i + per_row]:
            label = labels.get(value, value)
            mark = "✓ " if value == current else ""
            row.append(
                InlineKeyboardButton(
                    f"{mark}{label}", callback_data=f"istudio:set:{field}:{value}"
                )
            )
        rows.append(row)
    rows.append([InlineKeyboardButton("🎛 بازگشت به استودیو", callback_data="istudio:home")])
    return InlineKeyboardMarkup(rows)


async def image_gallery_view(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    """گالری تصاویر کاربر: فهرست آخرین‌ها با دکمهٔ مشاهده و حذف."""
    assets = getattr(deps, "image_assets", None)
    rows = await assets.list(user_id, limit=8) if assets is not None else []
    if not rows:
        return (
            "🖼 گالری من\n\nهنوز تصویری نساخته‌ای؛ از استودیو اولین تصویرت را بساز.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🎛 استودیو", callback_data="istudio:home")],
                    back_row(),
                ]
            ),
        )
    lines = ["🖼 گالری من — آخرین تصاویر:", ""]
    buttons: list[list[InlineKeyboardButton]] = []
    for idx, row in enumerate(rows, 1):
        snippet = (row["prompt"] or "").strip().replace("\n", " ")[:36]
        genre_label = GENRE_FA.get(row["genre"], row["genre"] or "—")
        lines.append(f"{idx}. {snippet} · {genre_label} · {row['aspect']}")
        buttons.append(
            [
                InlineKeyboardButton(f"👁 مشاهدهٔ #{idx}", callback_data=f"imgallery:view:{row['id']}"),
                InlineKeyboardButton("🗑", callback_data=f"imgallery:del:{row['id']}"),
            ]
        )
    buttons.append([InlineKeyboardButton("🎛 استودیو", callback_data="istudio:home")])
    buttons.append(back_row())
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def send_image_asset(deps: Deps, user_id: int, chat_id: int, asset_id: str, bot) -> bool:
    assets = getattr(deps, "image_assets", None)
    if assets is None:
        return False
    asset = await assets.get(user_id, asset_id)
    if asset is None or not Path(asset["path"]).exists():
        return False
    data = await asyncio.to_thread(Path(asset["path"]).read_bytes)
    caption = f"🖼 {(asset['prompt'] or '')[:200]}"
    await bot.send_photo(chat_id, BytesIO(data), caption=caption)
    return True


def _back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([back_row()])


def _credit_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⭐ خرید اعتبار", callback_data="nav:economy")],
            back_row(),
        ]
    )


def _result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔁 دوباره", callback_data="istudio:generate"), InlineKeyboardButton("🎛 استودیو", callback_data="studio:open")],
            [InlineKeyboardButton("🖼 گالری من", callback_data="imgallery:open")],
            back_row(),
        ]
    )


def _as_image_list(result) -> list[bytes]:
    if isinstance(result, (list, tuple)):
        return [bytes(item) for item in result if item]
    return [bytes(result)] if result else []


async def _save_image_asset(
    deps: Deps, user_id: int, png: bytes, prompt: str,
    genre: str, light: str, aspect: str, kind: str,
) -> None:
    assets = getattr(deps, "image_assets", None)
    if assets is None:
        return
    try:
        await assets.add(user_id, png, prompt, genre, light, aspect, kind)
    except Exception as exc:
        logger.warning("image asset save failed: %s", exc)


async def on_image_edit(deps: Deps, user_id: int, chat_id: int, image: bytes, prompt: str, bot) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(
            chat_id, "🖼 عکست را همراه با یک جمله بفرست تا بدانم چطور ویرایش کنم.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.tools.image_enabled:
        await bot.send_message(
            chat_id, "🎨 تولید تصویر در این نسخه غیرفعال است.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ سهمیهٔ تصویر فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
                reply_markup=_back_markup(),
            )
            return
        if deps.credits is not None and not await deps.credits.spend(user_id, 1, "image_edit"):
            await bot.send_message(
                chat_id,
                "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                reply_markup=_credit_markup(),
            )
            return
    studio = _studio(deps.user_state.setdefault(user_id, {}).get("studio", DEFAULT_STUDIO))
    aspect = studio.get("aspect") if studio.get("aspect") in SIZES else "1:1"
    total = max(1, min(int(studio.get("n", 1) or 1), 4))
    charged = (
        not deps.settings.bot.unlimited
        and user_id not in deps.settings.bot.admin_ids
        and deps.credits is not None
    )
    card = await ProgressCard.start(deps, user_id, chat_id, bot, "🖼 ویرایش عکس", "upload_photo")
    delivered = 0
    images: list[bytes] = []
    cancelled = False
    error_text: str | None = None
    try:
        client = ImageClient(deps.settings)
        for index in range(total):
            if card.cancelled():
                cancelled = True
                break
            await card.stage(f"ویرایش تصویر {index + 1}/{total}", min(2 + index, 7))
            try:
                result = await client.edit(
                    image,
                    prompt,
                    deps.settings.models.image_model,
                    SIZES[aspect],
                )
            except ImageError as exc:
                error_text = str(exc)
                break
            if card.cancelled():
                cancelled = True
                break
            images.extend(_as_image_list(result))

        if images:
            await card.stage("ارسال نتیجه", 8)
            for i, png in enumerate(images):
                markup = _result_keyboard() if i == len(images) - 1 else None
                await bot.send_photo(
                    chat_id,
                    BytesIO(png),
                    caption=f"🖼 ویرایش: {prompt[:120]}\n{i + 1}/{total}",
                    reply_markup=markup,
                )
                delivered += 1
                await _save_image_asset(
                    deps, user_id, png, prompt, studio["genre"], studio["light"], aspect, "edit"
                )

        if cancelled:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image_edit")
            await card.failed(
                "ویرایش توسط کاربر لغو شد" if delivered == 0
                else f"ویرایش توسط کاربر لغو شد ({delivered} تصویر ساخته شد)."
            )
            return
        if error_text:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image_edit")
            await card.failed(
                error_text if delivered == 0
                else f"{delivered} از {total} تصویر ساخته شد؛ {error_text}"
            )
            return
        if delivered == 0:
            raise ImageError("تصویری تولید نشد.")
        if delivered < total:
            await card.failed(f"{delivered} از {total} تصویر ساخته شد.")
            return
        await card.done("🖼 ویرایش تمام شد")
    except ImageError as exc:
        if charged and delivered == 0:
            await deps.credits.add(user_id, 1, "refund:image_edit")
        await card.failed(str(exc))
    finally:
        if not card.closed:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image_edit")
            await card.failed("ویرایش با خطای غیرمنتظره متوقف شد.")


async def on_pending_image(deps, user_id: int, bot, chat_id: int | None = None) -> bool:
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_image"):
        return False
    prompt = state.pop("image_prompt", "")
    state.pop("awaiting_image", None)
    engineered = state.pop("image_engineered", False)
    studio = _studio(state.get("studio", DEFAULT_STUDIO))
    await on_image(
        deps,
        user_id,
        chat_id or user_id,
        prompt,
        bot,
        genre=studio["genre"],
        light=studio["light"],
        aspect=studio["aspect"],
        n=studio["n"],
        engineer=engineered,
    )
    return True


async def on_image(
    deps: Deps,
    user_id: int,
    chat_id: int,
    prompt: str,
    bot,
    genre: str = "cinematic",
    light: str = "golden",
    aspect: str = "1:1",
    n: int = 1,
    engineer: bool = False,
) -> None:
    prompt = (prompt or "").strip()
    if not prompt:
        await bot.send_message(chat_id, "🎬 توصیف تصویر را بفرست تا بسازم.", reply_markup=_back_markup())
        return
    if not deps.settings.tools.image_enabled:
        await bot.send_message(
            chat_id, "🎨 تولید تصویر در این نسخه غیرفعال است.", reply_markup=_back_markup()
        )
        return
    if not deps.settings.bot.unlimited and user_id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ سهمیهٔ تصویر فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
                reply_markup=_back_markup(),
            )
            return
        if deps.credits is not None and not await deps.credits.spend(user_id, 1, "image"):
            await bot.send_message(
                chat_id,
                "⭐ اعتبار کافی نیست. با /buy اعتبار بخر یا /balance را ببین.",
                reply_markup=_credit_markup(),
            )
            return
    genre = genre if genre in GENRES else "cinematic"
    light = light if light in LIGHTS else "golden"
    aspect = aspect if aspect in ASPECTS else "1:1"
    total = max(1, min(int(n or 1), 4))
    card = await ProgressCard.start(deps, user_id, chat_id, bot, "🎬 ساخت تصویر سینمایی", "upload_photo")
    charged = (
        not deps.settings.bot.unlimited
        and user_id not in deps.settings.bot.admin_ids
        and deps.credits is not None
    )
    delivered = 0
    images: list[bytes] = []
    cancelled = False
    error_text: str | None = None
    try:
        if engineer:
            await card.stage("تقویت پرامپت", 1)
            prompt = await _enhance_prompt(prompt, genre, light, aspect, deps.settings)
        else:
            prompt = _enhance(prompt, genre, light)
        client = ImageClient(deps.settings)
        for index in range(total):
            if card.cancelled():
                cancelled = True
                break
            await card.stage(f"ساخت تصویر {index + 1}/{total}", min(2 + index, 7))
            try:
                result = await client.generate(prompt, deps.settings.models.image_model, SIZES[aspect])
            except ImageError as exc:
                error_text = str(exc)
                break
            if card.cancelled():
                cancelled = True
                break
            images.extend(_as_image_list(result))

        if images:
            await card.stage("ارسال نتیجه", 8)
            for i, png in enumerate(images):
                markup = _result_keyboard() if i == len(images) - 1 else None
                await bot.send_photo(
                    chat_id,
                    BytesIO(png),
                    caption=f"🎬 {prompt[:120]}\n{GENRE_FA[genre]} · {LIGHT_FA[light]} · {aspect} · {i + 1}/{total}",
                    reply_markup=markup,
                )
                delivered += 1
                await _save_image_asset(deps, user_id, png, prompt, genre, light, aspect, "generate")

        if cancelled:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image")
            await card.failed(
                "تولید توسط کاربر لغو شد" if delivered == 0
                else f"تولید توسط کاربر لغو شد ({delivered} تصویر ساخته شد)."
            )
            return
        if error_text:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image")
            await card.failed(
                error_text if delivered == 0
                else f"{delivered} از {total} تصویر ساخته شد؛ {error_text}"
            )
            return
        if delivered == 0:
            raise ImageError("تصویری تولید نشد.")
        if delivered < total:
            await card.failed(f"{delivered} از {total} تصویر ساخته شد.")
            return
        await card.done("🎬 تصویر آماده شد")
    except ImageError as exc:
        if charged and delivered == 0:
            await deps.credits.add(user_id, 1, "refund:image")
        await card.failed(str(exc))
    finally:
        if not card.closed:
            if charged and delivered == 0:
                await deps.credits.add(user_id, 1, "refund:image")
            await card.failed("ساخت تصویر با خطای غیرمنتظره متوقف شد.")
