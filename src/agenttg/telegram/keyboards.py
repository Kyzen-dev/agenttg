"""Inline keyboards: button-first navigation (no dead ends)."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from agenttg.memory import MemoryFact

VOICE_MODES_FA = {"off": "خاموش", "on": "همیشه", "auto": "خودکار"}
_NEXT_VOICE = {"off": "auto", "auto": "on", "on": "off"}


def start_keyboard(public_url: str | None = None) -> InlineKeyboardMarkup:
    first = (
        InlineKeyboardButton("🎛 پنل وب", web_app=WebAppInfo(url=public_url))
        if public_url and public_url.startswith("https://")
        else InlineKeyboardButton("📩 پشتیبانی", callback_data="nav:support_send")
    )
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("💬 شروع گفتگو", callback_data="nav:chat")],
            [
                InlineKeyboardButton("🔍 تحقیق سریع", callback_data="nav:research"),
                InlineKeyboardButton("📺 یوتیوب", callback_data="yt:new"),
            ],
            [
                InlineKeyboardButton("🎙 استودیوی صدا", callback_data="vstudio:open"),
                InlineKeyboardButton("🎬 استودیوی تصویر", callback_data="studio:open"),
            ],
            [
                InlineKeyboardButton("🧠 حافظهٔ من", callback_data="nav:memory"),
                InlineKeyboardButton("📚 اسناد من", callback_data="nav:docs"),
            ],
            [
                InlineKeyboardButton("⏰ یادآورها", callback_data="nav:reminders"),
                InlineKeyboardButton("🌅 Briefing روزانه", callback_data="nav:briefing"),
            ],
            [
                InlineKeyboardButton("⚙️ تنظیمات", callback_data="nav:settings"),
                InlineKeyboardButton("⭐ اعتبار", callback_data="nav:economy"),
            ],
            [first, InlineKeyboardButton("❓ راهنما", callback_data="nav:help")],
            [InlineKeyboardButton("📊 هفتهٔ من", callback_data="nav:weekly")],
        ]
    )


def back_row() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start")]


def panel_keyboard(username: str | None = None) -> InlineKeyboardMarkup:
    """Safe keyboard for inline messages: web_app buttons are forbidden there."""
    url = f"https://t.me/{username}" if username else "https://t.me"
    return InlineKeyboardMarkup([[InlineKeyboardButton("🎛 پنل", url=url)]])


def settings_keyboard(
    voice_mode: str,
    is_admin: bool = False,
    language: str = "fa",
    briefing_enabled: bool = True,
    persona_label: str = "پیش‌فرض",
) -> InlineKeyboardMarkup:
    lang_is_fa = (language or "fa").lower().startswith("fa")
    rows = [
        [
            InlineKeyboardButton(
                f"🎙 پاسخ صوتی: {VOICE_MODES_FA.get(voice_mode, 'خاموش')} ✓",
                callback_data=f"set_voice:{_NEXT_VOICE.get(voice_mode, 'auto')}",
            )
        ],
        [
            InlineKeyboardButton(
                f"🌐 زبان پاسخ: {'فارسی ✓' if lang_is_fa else 'English ✓'}",
                callback_data="set_lang:en" if lang_is_fa else "set_lang:fa",
            ),
            InlineKeyboardButton(
                f"🌅 Briefing روزانه: {'روشن ✓' if briefing_enabled else 'خاموش'}",
                callback_data="set_briefing:off" if briefing_enabled else "set_briefing:on",
            ),
        ],
    ]
    rows.append([InlineKeyboardButton(f"🎭 لحن دستیار: {persona_label}", callback_data="persona:next")])
    rows.append([InlineKeyboardButton("📦 خروجی داده‌های من", callback_data="nav:export_send")])
    if is_admin:
        rows.append([InlineKeyboardButton("🤖 تغییر مدل", callback_data="nav:model")])
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


def memory_keyboard(facts: list[MemoryFact]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("➕ افزودن حافظه", callback_data="mem:add")],
        *[
            [InlineKeyboardButton(f"🗑 {f.text[:25]}", callback_data=f"forget:{f.key}")]
            for f in facts[:10]
        ],
    ]
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


def voice_choice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎙 ویس → متن", callback_data="voice:stt"),
                InlineKeyboardButton("🗣 متن → صدا", callback_data="tts:text"),
            ],
            [
                InlineKeyboardButton("🎬 استودیو تصویر", callback_data="studio:open"),
                InlineKeyboardButton("🏠 بازگشت", callback_data="nav:start"),
            ],
        ]
    )


def retry_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("🔁 تلاش مجدد", callback_data="retry:last")]]
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


def chat_nav_keyboard(include_feedback: bool = True) -> InlineKeyboardMarkup:
    """ناوبری ثابت زیر پاسخ نهایی چت: منوی اصلی، گفتگوی جدید، پاسخ دوباره و بازخورد.

    دکمه‌های خانه/گفتگوی جدید پیام جدید می‌فرستند (نه ویرایش پاسخ) تا متن پاسخ حفظ شود.
    """
    rows = [
        [
            InlineKeyboardButton("🏠 منوی اصلی", callback_data="nav:home_send"),
            InlineKeyboardButton("🆕 گفتگوی جدید", callback_data="nav:new_send"),
        ]
    ]
    if include_feedback:
        rows.append(
            [
                InlineKeyboardButton("🔁 پاسخ دوباره", callback_data="regen:last"),
                InlineKeyboardButton("👍", callback_data="fb:up"),
                InlineKeyboardButton("👎", callback_data="fb:dn"),
            ]
        )
    return InlineKeyboardMarkup(rows)


def post_feedback_keyboard() -> InlineKeyboardMarkup:
    """کیبورد جایگزین زیر پاسخ پس از ثبت بازخورد: پاسخ دوباره + ناوبری، بدون دکمه‌های رأی."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔁 پاسخ دوباره", callback_data="regen:last")],
            [
                InlineKeyboardButton("🏠 منوی اصلی", callback_data="nav:home_send"),
                InlineKeyboardButton("🆕 گفتگوی جدید", callback_data="nav:new_send"),
            ],
        ]
    )


def stop_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⛔ توقف", callback_data="stop:gen")]])
