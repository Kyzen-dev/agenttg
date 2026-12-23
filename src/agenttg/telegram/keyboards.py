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


def briefing_keyboard() -> InlineKeyboardMarkup:
    """کیبورد پیام Briefing: به‌روزرسانی، تنظیمات، یادآورها و منوی اصلی."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 به‌روزرسانی", callback_data="briefing:refresh"),
                InlineKeyboardButton("⚙️ تنظیمات Briefing", callback_data="briefing:settings"),
            ],
            [
                InlineKeyboardButton("⏰ یادآورها", callback_data="nav:reminders"),
                InlineKeyboardButton("🏠 منوی اصلی", callback_data="nav:start"),
            ],
        ]
    )


def briefing_settings_keyboard(
    sections: list[tuple[str, str, bool]],
    *,
    enabled: bool,
    news_count: int,
    city_label: str,
) -> InlineKeyboardMarkup:
    """پنل شخصی‌سازی Briefing؛ هر بخش، شهر هوا و تعداد اخبار قابل کنترل است."""
    fa_count = str(news_count).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"🔔 ارسال روزانه: {'روشن ✓' if enabled else 'خاموش'}",
                callback_data="brset:master:off" if enabled else "brset:master:on",
            )
        ]
    ]
    for i in range(0, len(sections), 2):
        row = []
        for key, label, is_on in sections[i : i + 2]:
            mark = "✅" if is_on else "⬜"
            row.append(
                InlineKeyboardButton(f"{mark} {label}", callback_data=f"brset:toggle:{key}")
            )
        rows.append(row)
    rows.append(
        [
            InlineKeyboardButton(f"📰 تعداد اخبار: {fa_count}", callback_data="brset:news:next"),
            InlineKeyboardButton(f"🏙 شهر هوا: {city_label}", callback_data="brset:city:next"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton("👁 پیش‌نمایش Briefing", callback_data="brset:preview"),
            InlineKeyboardButton("♻️ پیش‌فرض", callback_data="brset:reset"),
        ]
    )
    rows.append([InlineKeyboardButton("↩️ بازگشت به تنظیمات", callback_data="nav:settings")])
    return InlineKeyboardMarkup(rows)


def back_markup_for(chat_id: int) -> InlineKeyboardMarkup | None:
    """دکمهٔ بازگشت استاندارد برای پیام‌های اطلاع‌رسانی؛ فقط در چت خصوصی."""
    if chat_id and chat_id > 0:
        return InlineKeyboardMarkup([back_row()])
    return None


# موضوع‌های آمادهٔ «تحقیق سریع»: (برچسب دکمه، پرامپت کامل)
RESEARCH_PRESETS: list[tuple[str, str]] = [
    ("📰 اخبار AI امروز", "آخرین اخبار هوش مصنوعی امروز را با منبع و لینک بگو؛ تیتر هر خبر را جدا بنویس."),
    ("💱 ارز و طلای امروز", "قیمت لحظه‌ای دلار، یورو و طلای ۱۸ عیار در ایران امروز چقدر است؟ با منبع و واحد تومان بگو."),
    ("₿ بیت‌کوین امروز", "قیمت امروز بیت‌کوین و وضعیت کلی بازار رمزارزها را با درصد تغییر ۲۴ ساعته و منبع بگو."),
    ("🌍 اخبار روز ایران و جهان", "مهم‌ترین اخبار ایران و جهان امروز را در چند تیتر کوتاه با منبع بگو."),
    ("🌤 هوای تهران امروز", "وضعیت هوای تهران امروز و فردا را بگو (دما، بارش و توصیهٔ کوتاه)."),
    ("📱 فناوری و گجت‌های تازه", "تازه‌ترین اخبار فناوری و گجت‌های امروز را با منبع و لینک خلاصه کن."),
]


def research_keyboard(fast: bool = False) -> InlineKeyboardMarkup:
    """دکمه‌های تحقیق سریع؛ در حالت سریع preset ها با مدل کمکی (ارزان و سریع) اجرا می‌شوند."""
    rows: list[list[InlineKeyboardButton]] = []
    mode = "f" if fast else "q"
    for i in range(0, len(RESEARCH_PRESETS), 2):
        row = []
        for idx in range(i, min(i + 2, len(RESEARCH_PRESETS))):
            label = RESEARCH_PRESETS[idx][0]
            row.append(InlineKeyboardButton(label, callback_data=f"research:{mode}:{idx}"))
        rows.append(row)
    toggle = "⚡ حالت سریع: روشن ✓" if fast else "⚡ حالت سریع: خاموش"
    rows.append([InlineKeyboardButton(toggle, callback_data="research:fast")])
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


def model_picker_keyboard(options: list[tuple[str, str]], current_spec: str) -> InlineKeyboardMarkup:
    """دکمه‌های انتخاب مدل شخصی؛ options از (spec, label) ساخته می‌شود."""
    rows = []
    for idx, (spec, label) in enumerate(options):
        mark = "✓ " if spec == current_spec else ""
        rows.append(
            [InlineKeyboardButton(f"{mark}🤖 {label}", callback_data=f"model:set:{idx}")]
        )
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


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
    model_label: str = "پیش‌فرض",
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
    rows.append([InlineKeyboardButton(f"🤖 مدل من: {model_label}", callback_data="model:pick")])
    rows.append([InlineKeyboardButton("⚙️ شخصی‌سازی Briefing", callback_data="briefing:settings")])
    rows.append([InlineKeyboardButton("📦 خروجی داده‌های من", callback_data="nav:export_send")])
    rows.append([InlineKeyboardButton("🗑 حذف حساب و داده‌ها", callback_data="account:delete")])
    if is_admin:
        rows.append([InlineKeyboardButton("🤖 تغییر مدل", callback_data="nav:model")])
    rows.append(back_row())
    return InlineKeyboardMarkup(rows)


def delete_confirm_keyboard() -> InlineKeyboardMarkup:
    """تأیید دو مرحله‌ای حذف حساب؛ دکمهٔ انصراف به تنظیمات برمی‌گردد."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ تأیید حذف کامل", callback_data="account:delete:confirm")],
            [InlineKeyboardButton("↩️ انصراف", callback_data="account:delete:cancel")],
        ]
    )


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
