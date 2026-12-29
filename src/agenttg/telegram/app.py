"""PTB Application wiring: handlers, callbacks, errors, scoped commands."""
from __future__ import annotations

import base64
import logging
import time

from telegram import BotCommand, BotCommandScopeChat, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChosenInlineResultHandler,
    CommandHandler,
    InlineQueryHandler,
    MessageHandler,
    PreCheckoutQueryHandler,
    TypeHandler,
    filters,
)

from agenttg.briefing import (
    briefing_city_label,
    briefing_section_rows,
    briefing_settings_text,
    build_briefing,
    cycle_briefing_city,
    cycle_briefing_news_count,
    load_briefing_prefs,
    plain_briefing_text,
    reset_briefing_prefs,
    send_briefing,
    send_briefing_text,
    set_briefing_enabled,
    toggle_briefing_section,
)
from agenttg.config import Settings
from agenttg.telegram import handlers as h
from agenttg.telegram import research_handlers as rh
from agenttg.telegram.account_handlers import (
    DELETE_PROMPT_TEXT,
    delete_done_text,
    erase_user_data,
    forward_support,
    send_user_export,
)
from agenttg.telegram.admin_handlers import (
    admin_keyboard,
    clear_admin_pending,
    handle_admin_callback,
    handle_admin_text,
    panel_text,
)
from agenttg.telegram.auth import AuthMiddleware, is_admin, is_staff, is_support
from agenttg.telegram.document_handlers import on_docs, on_document, on_forgetdoc
from agenttg.telegram.economy_handlers import (
    answer_pre_checkout,
    apply_successful_payment,
    buy_keyboard,
    on_balance,
    on_buy,
    send_package_invoice,
)
from agenttg.telegram.history_handlers import on_history
from agenttg.telegram.image_handlers import (
    DEFAULT_STUDIO,
    image_gallery_view,
    istudio_keyboard,
    istudio_text,
    on_image,
    on_image_edit,
    on_image_edit_request,
    on_istudio_generate,
    on_istudio_set,
    on_istudio_styletransfer,
    on_pending_image,
    on_studio,
    on_studio_generate,
    on_studio_set,
    picker_keyboard,
    picker_text,
    send_image_asset,
    studio_keyboard,
    studio_text,
)
from agenttg.telegram.inline_handlers import (
    on_chosen_inline_result,
    on_inline_query,
    on_inline_show,
)
from agenttg.telegram.keyboards import (
    RESEARCH_PRESETS,
    back_markup_for,
    back_row,
    briefing_keyboard,
    briefing_settings_keyboard,
    delete_confirm_keyboard,
    model_picker_keyboard,
    panel_keyboard,
    post_feedback_keyboard,
    research_keyboard,
    settings_keyboard,
    start_keyboard,
    voice_choice_keyboard,
)
from agenttg.telegram.link_handlers import extract_http_link, handle_link_summarize, on_link_detected
from agenttg.telegram.payment_handlers import (
    method_unavailable_message,
    on_admin_payment_action,
    on_admin_payments,
    on_pay_cancel,
    on_pay_card,
    on_pay_check,
    on_pay_crypto,
    on_pay_online,
    on_pay_track_prompt,
    on_payment_pick,
    on_pending_payment_track,
)
from agenttg.telegram.promo_handlers import (
    on_pay_promo_clear,
    on_pay_promo_prompt,
    on_promo_code_input,
    redeem_command,
)
from agenttg.telegram.reminder_handlers import on_cancel_reminder, on_reminders
from agenttg.telegram.summary_handlers import on_summary
from agenttg.telegram.support_handlers import (
    handle_support_reply_to_message,
    handle_ticket_input,
    submit_user_support,
    support_prompt,
)
from agenttg.telegram.tts_handlers import VOICES, on_pending_tts, on_tts, tts_model_keyboard
from agenttg.telegram.voice_studio_handlers import (
    on_voice_studio,
    on_voice_studio_generate,
    on_voice_studio_set,
    on_voice_studio_stt,
    send_voice_asset,
    voice_assets_view,
    voice_studio_keyboard,
    voice_studio_state,
    voice_studio_text,
)
from agenttg.telegram.youtube_handlers import (
    extract_youtube_link,
    handle_youtube_summarize,
    on_youtube_command,
    on_youtube_link_detected,
    on_youtube_text,
    youtube_input_keyboard,
)
from agenttg.telegram_actions.aliases import AliasStore
from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.journal import MessageJournal
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)

# سقف حجم ورودی‌ها پیش از دانلود (تلگرام Bot API هم دانلود بالای ۲۰ مگابایت را رد می‌کند)
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_AUDIO_BYTES = 20 * 1024 * 1024

BASE_COMMANDS = [
    ("start", "شروع و معرفی"),
    ("new", "گفتگوی جدید"),
    ("youtube", "خلاصهٔ یوتیوب"),
    ("summary", "خلاصهٔ چت گروه"),
    ("groupreport", "گزارش ۷ روز گروه"),
    ("stop", "توقف پاسخ"),
    ("cancel", "لغو عملیات در انتظار"),
    ("memory", "حافظهٔ من"),
    ("reminders", "یادآورهای من"),
    ("briefing", "اخبار روزانه"),
    ("docs", "اسناد من"),
    ("voice", "حالت پاسخ صوتی"),
    ("tts", "تبدیل متن به صدا"),
    ("rates", "نرخ ارز و طلا"),
    ("weather", "هوای شهر"),
    ("news", "اخبار روز"),
    ("buy", "خرید اعتبار"),
    ("balance", "موجودی اعتبار"),
    ("invite", "دعوت دوستان"),
    ("weekly", "هفتهٔ من"),
    ("settings", "تنظیمات"),
    ("image", "ساخت تصویر"),
    ("studio", "استودیوی تصویر"),
    ("export", "خروجی داده‌های من"),
    ("delete", "حذف حساب و داده‌های من"),
    ("support", "پشتیبانی و بازخورد"),
    ("redeem", "ثبت کد هدیه"),
    ("terms", "شرایط استفاده"),
    ("privacy", "حریم خصوصی"),
    ("alias", "نام مستعار مخاطب"),
    ("help", "راهنما"),
]
ADMIN_EXTRA = [
    ("model", "تغییر مدل"),
    ("status", "وضعیت سرویس"),
    ("audit", "گزارش اکشن‌ها"),
    ("payments", "سفارش‌های پرداخت"),
    ("admin", "پنل مدیریت"),
]
SUPPORT_EXTRA = [
    ("admin", "پنل مدیریت"),
]


def commands_for(is_admin: bool, is_support: bool = False) -> list[tuple[str, str]]:
    if is_admin:
        return BASE_COMMANDS + ADMIN_EXTRA
    if is_support:
        return BASE_COMMANDS + SUPPORT_EXTRA
    return BASE_COMMANDS


def _start_kb(deps, chat_id: int | None = None) -> InlineKeyboardMarkup:
    # دکمهٔ web_app فقط در چت خصوصی مجاز است؛ در گروه‌ها نسخهٔ امن بدون web_app
    is_private = chat_id is None or chat_id > 0
    public_url = deps.settings.webapp.public_url if deps.settings.webapp.enabled else None
    return start_keyboard(public_url if is_private else None)


async def _prefs(deps, uid: int) -> dict:
    """تنظیمات مؤثر کاربر: حالت صوتی، زبان پاسخ، وضعیت Briefing روزانه."""
    stored: dict = {}
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(uid)
    state = deps.user_state.get(uid, {})
    briefing_raw = state.get("briefing_enabled") or stored.get("briefing_enabled")
    return {
        "voice_mode": state.get("voice_mode") or stored.get("voice_mode") or h.voice_mode_of(deps, uid),
        "language": state.get("language") or stored.get("language") or "fa",
        "briefing_enabled": briefing_raw != "off",
        "persona_tone": state.get("persona_tone") or stored.get("persona_tone") or deps.settings.persona.tone,
        "model_spec": state.get("model_spec") or stored.get("model_spec") or deps.settings.models.main,
    }


async def _settings_keyboard(deps, uid: int) -> InlineKeyboardMarkup:
    """کیبورد تنظیمات با مقادیر ذخیره‌شدهٔ کاربر (حالت صوتی، زبان، Briefing)."""
    prefs = await _prefs(deps, uid)
    return settings_keyboard(
        prefs["voice_mode"],
        is_admin(deps.settings, uid),
        language=prefs["language"],
        briefing_enabled=prefs["briefing_enabled"],
        persona_label=h.persona_preset_label(prefs["persona_tone"]),
        model_label=h.model_label(prefs["model_spec"]),
    )


async def _settings_text(deps, uid: int) -> str:
    prefs = await _prefs(deps, uid)
    return h.settings_text(
        voice_mode=prefs["voice_mode"],
        language=prefs["language"],
        briefing_enabled=prefs["briefing_enabled"],
        persona_tone=prefs["persona_tone"],
        model_spec=prefs["model_spec"],
    )


async def _briefing_panel(deps, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    """پنل شخصی‌سازی Briefing: متن وضعیت + کیبورد کامل بخش‌ها."""
    prefs = await load_briefing_prefs(deps, uid)
    markup = briefing_settings_keyboard(
        briefing_section_rows(prefs),
        enabled=prefs.enabled,
        news_count=prefs.news_count,
        city_label=briefing_city_label(prefs.city),
    )
    return briefing_settings_text(prefs), markup


async def _show_briefing(query, deps, uid: int, chat_id: int, context, *, force_refresh: bool) -> None:
    """به‌روزرسانی/نمایش Briefing در همان پیام با fallback به متن ساده یا پیام جدید."""
    await _safe_edit(query, "⏳ در حال به‌روزرسانی Briefing…")
    try:
        text = await build_briefing(deps, uid, force_refresh=force_refresh)
    except Exception as exc:
        logger.warning("briefing build failed for %s: %s", uid, exc)
        await _safe_edit(
            query,
            "⚠️ ساخت Briefing الان ممکن نشد؛ کمی بعد دوباره تلاش کن.",
            reply_markup=briefing_keyboard(),
        )
        return
    try:
        ok = await _safe_edit(
            query,
            text,
            reply_markup=briefing_keyboard(),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except BadRequest as exc:
        message = str(exc).lower()
        if "parse" not in message and "entit" not in message:
            raise
        ok = await _safe_edit(query, plain_briefing_text(text), reply_markup=briefing_keyboard())
    if not ok:
        try:
            await send_briefing_text(context.bot, chat_id, text)
        except Exception as exc:
            logger.warning("briefing fallback send failed for %s: %s", uid, exc)


def _private_back_markup(update) -> InlineKeyboardMarkup | None:
    """دکمهٔ بازگشت فقط در چت خصوصی (در گروه منوی شروع بی‌معناست)."""
    chat = getattr(update, "effective_chat", None)
    if chat is not None and getattr(chat, "type", None) == "private":
        return InlineKeyboardMarkup([back_row()])
    return None


async def _post_init(app: Application) -> None:
    if app.bot_data.get("_runtime_ready"):
        return
    settings = app.bot_data["settings"]
    journal = MessageJournal(actions_db_path(settings))
    await journal.setup()
    app.bot_data["journal"] = journal
    deps = app.bot_data.get("deps")
    if deps is not None:
        deps.journal = journal
    approvals = ApprovalManager(actions_db_path(settings))
    await approvals.setup()
    await approvals.expire_pending()
    await approvals.prune()
    app.bot_data["approvals"] = approvals
    await journal.prune()
    audit = AuditLog(actions_db_path(settings))
    await audit.setup()
    await audit.prune()
    aliases = AliasStore(actions_db_path(settings))
    await aliases.setup()
    app.bot_data["aliases"] = aliases
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in commands_for(False)])
    except Exception as exc:
        logger.warning("set_my_commands failed (non-fatal): %s", exc)
    for admin_id in settings.bot.admin_ids:
        try:
            await app.bot.set_my_commands(
                [BotCommand(c, d) for c, d in commands_for(True)],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception as exc:
            logger.warning("set_my_commands for admin %s failed (non-fatal): %s", admin_id, exc)
    admin_set = set(settings.bot.admin_ids)
    for support_id in settings.bot.support_ids:
        if support_id in admin_set:
            continue
        try:
            await app.bot.set_my_commands(
                [BotCommand(c, d) for c, d in commands_for(False, is_support=True)],
                scope=BotCommandScopeChat(chat_id=support_id),
            )
        except Exception as exc:
            logger.warning("set_my_commands for support %s failed (non-fatal): %s", support_id, exc)
    if settings.webapp.enabled and settings.webapp.public_url.startswith("https://"):
        from telegram import MenuButtonWebApp, WebAppInfo

        try:
            await app.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="🎛 پنل", web_app=WebAppInfo(url=settings.webapp.public_url))
            )
        except Exception as exc:
            logger.warning("set_chat_menu_button failed (non-fatal): %s", exc)
    app.bot_data["_runtime_ready"] = True


async def _cmd_start(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    referrer = 0
    if context.args and context.args[0].startswith("ref_"):
        try:
            candidate = int(context.args[0][4:])
        except ValueError:
            candidate = 0
        if candidate > 0 and candidate != uid:
            referrer = candidate
    if deps.credits is not None:
        try:
            if hasattr(deps.credits, "start_user"):
                _, referral_granted = await deps.credits.start_user(uid, referrer)
            else:
                # سازگاری با استورهای سادهٔ تست
                is_new = not await deps.credits.history(uid, 1)
                await deps.credits.ensure_welcome(uid)
                referral_granted = False
                if is_new and referrer:
                    await deps.credits.add(referrer, 1, f"referral:{uid}")
                    await deps.credits.add(uid, 1, "referral_welcome")
                    referral_granted = True
        except Exception as exc:
            logger.warning("start grants failed for %s: %s", uid, exc)
            referral_granted = False
        if referral_granted and referrer:
            try:
                await context.bot.send_message(
                    referrer, "🎁 یک کاربر جدید با لینک دعوت تو وارد شد و ۱ اعتبار هدیه گرفتی!"
                )
            except Exception:
                pass
    if context.args and context.args[0].lower() == "buy":
        await _cmd_buy(update, context)
        return
    await update.message.reply_text(h.START_TEXT, reply_markup=_start_kb(deps))


async def _cmd_buy(update, context):
    deps = context.bot_data["deps"]
    text, markup = await on_buy(deps, update.effective_user.id)
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_balance(update, context):
    deps = context.bot_data["deps"]
    await update.message.reply_text(
        await on_balance(deps, update.effective_user.id), reply_markup=buy_keyboard()
    )


async def _cmd_payments(update, context):
    deps = context.bot_data["deps"]
    if not is_admin(deps.settings, update.effective_user.id):
        await update.message.reply_text(
            "⛔ فقط مالک ربات به فهرست سفارش‌های پرداخت دسترسی دارد.",
            reply_markup=_private_back_markup(update),
        )
        return
    text, markup = await on_admin_payments(deps)
    await update.message.reply_text(text, reply_markup=markup)


def _news_topic_for_arg(arg: str) -> tuple[str, str, str]:
    """(topic_key, label, short_arg) for /news <ai|tech|world>."""
    raw = (arg or "").strip()
    low = raw.lower()
    if low.startswith(("ai", "هوش")):
        return "ai_news", "هوش مصنوعی", "ai"
    if low.startswith(("tech", "فناوری", "تکنولوژی", "گجت")):
        return "tech_news", "فناوری و گجت", "tech"
    return "world_news", "ایران و جهان", "world"


async def live_topic_reply(
    deps, topic: str, arg: str = ""
) -> tuple[str, InlineKeyboardMarkup]:
    """پاسخ زندهٔ دستورهای /rates /weather /news از منابع مستقیم (بدون توهم مدل)."""
    topic = (topic or "").strip().lower()
    if topic in ("rates", "market"):
        prompt = "قیمت لحظه‌ای دلار، یورو و طلای ۱۸ عیار در ایران امروز"
        topic_key = "market"
        refresh = "quick:rates"
        title = "نرخ ارز و طلا"
    elif topic == "crypto":
        prompt = "قیمت امروز بیت‌کوین و وضعیت بازار رمزارز"
        topic_key = "crypto"
        refresh = "quick:crypto"
        title = "بیت‌کوین"
    elif topic == "weather":
        city = (arg or "").strip()[:20] or "تهران"
        prompt = f"وضعیت هوای {city} امروز و فردا"
        topic_key = "weather"
        refresh = f"quick:weather:{city}"
        title = f"هوای {city}"
    elif topic == "news":
        topic_key, label, short_arg = _news_topic_for_arg(arg)
        prompt = f"آخرین اخبار {label} امروز"
        refresh = f"quick:news:{short_arg}"
        title = f"اخبار {label}"
    else:
        return (
            "⚠️ موضوع زندهٔ ناشناخته است.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔍 تحقیق سریع", callback_data="nav:research")], back_row()]),
        )
    text = await rh.direct_research_answer(deps, prompt, topic_key)
    if not text:
        return (
            f"⚠️ دریافت {title} الان ممکن نشد؛ لطفاً کمی بعد دوباره تلاش کن.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔄 تلاش مجدد", callback_data=refresh)],
                    back_row(),
                ]
            ),
        )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 به‌روزرسانی", callback_data=refresh),
                InlineKeyboardButton("🔍 تحقیق سریع", callback_data="nav:research"),
            ],
            back_row(),
        ]
    )
    return text, markup


async def _cmd_rates(update, context):
    deps = context.bot_data["deps"]
    text, markup = await live_topic_reply(deps, "rates")
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_weather(update, context):
    deps = context.bot_data["deps"]
    text, markup = await live_topic_reply(deps, "weather", " ".join(context.args or []))
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_news(update, context):
    deps = context.bot_data["deps"]
    text, markup = await live_topic_reply(deps, "news", " ".join(context.args or []))
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_invite(update, context):
    uid = update.effective_user.id
    username = getattr(context.bot, "username", None)
    if username:
        link = f"https://t.me/{username}?start=ref_{uid}"
        text = (
            "🤝 دوستانت را دعوت کن — هر دو طرف هدیه می‌گیرید!\n\n"
            f"🔗 لینک دعوت اختصاصی تو:\n{link}\n\n"
            "📋 این پیام آماده را برای دوستانت بفرست:\n"
            "«بیا از دستیار هوشمند فارسی‌زبان تلگرام استفاده کنیم؛ گفتگو و تحقیق زنده، "
            "حافظهٔ شخصی، خلاصهٔ یوتیوب و ساخت تصویر و صدا. با این لینک شروع کن تا "
            f"هر دو نفر ۱ اعتبار هدیه بگیریم:\n{link}»\n\n"
            "هر دوست جدیدی که با این لینک وارد شود، هم تو و هم او ۱ اعتبار هدیه می‌گیرید."
        )
    else:
        text = "🔗 ساخت لینک دعوت ممکن نشد؛ چند لحظه بعد دوباره /invite بزن."
    await update.message.reply_text(text, reply_markup=_private_back_markup(update))


async def _cmd_weekly(update, context):
    deps = context.bot_data["deps"]
    await update.message.reply_text(
        await h.on_weekly(deps, update.effective_user.id),
        reply_markup=_private_back_markup(update),
    )


async def _cmd_groupreport(update, context):
    chat = update.effective_chat
    if chat.type == "private":
        await update.message.reply_text(
            "📊 گزارش گروه فقط داخل خود گروه کار می‌کند؛ آن را در گروه بزن.",
            reply_markup=_private_back_markup(update),
        )
        return
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if not is_admin(deps.settings, uid):
        allowed = False
        try:
            member = await context.bot.get_chat_member(chat.id, uid)
            status = getattr(member, "status", "")
            status_value = str(getattr(status, "value", status)).lower()
            allowed = status_value in ("administrator", "creator")
        except Exception:
            allowed = False
        if not allowed:
            await update.message.reply_text(
                "⛔ فقط ادمین‌های همین گروه یا مالک ربات می‌توانند گزارش گروه را بگیرند."
            )
            return
    journal = context.bot_data.get("journal")
    if journal is None or not hasattr(journal, "stats"):
        await update.message.reply_text("📊 ژورنال گروه آماده نیست؛ ربات را یک‌بار ری‌استارت کن.")
        return
    stats = await journal.stats(chat.id, 7)
    if not stats["count"]:
        await update.message.reply_text(
            "📊 در ۷ روز گذشته پیامی در ژورنال ثبت نشده است (ژورنال از زمان فعال‌شدن ربات پر می‌شود)."
        )
        return
    lines = [
        "📊 گزارش ۷ روز گروه",
        "",
        f"💬 پیام: {h._fa_num(stats['count'])} · 👥 شرکت‌کننده: {h._fa_num(stats['unique_users'])}",
    ]
    if stats["media"]:
        media_text = " · ".join(
            f"{kind}: {h._fa_num(n)}"
            for kind, n in sorted(stats["media"].items(), key=lambda kv: -kv[1])[:5]
        )
        lines.append(f"🖼 رسانه‌ها: {media_text}")
    lines.append("\n🏆 فعال‌ترین‌ها:")
    for name, count in stats["top_users"][:5]:
        lines.append(f"• {name}: {h._fa_num(count)} پیام")
    await update.message.reply_text("\n".join(lines))


def _style_source(update, context) -> str:
    args_text = " ".join(context.args or []).strip()
    if args_text:
        return args_text
    msg = getattr(update, "message", None)
    replied = getattr(msg, "reply_to_message", None) if msg is not None else None
    if replied is None:
        return ""
    return (getattr(replied, "text", None) or getattr(replied, "caption", None) or "").strip()


async def _cmd_style(update, context, style: str = "formal"):
    deps = context.bot_data["deps"]
    source = _style_source(update, context)
    command_name = "rasmi" if style == "formal" else "mohavere"
    label = "رسمی" if style == "formal" else "محاوره‌ای"
    if not source:
        await update.message.reply_text(
            f"🎭 متن را ریپلای کن و /{command_name} بزن، یا بعد از دستور بنویس: /{command_name} <متن>",
            reply_markup=_private_back_markup(update),
        )
        return
    try:
        out = await h.transform_style(deps, source, style)
    except Exception as exc:
        logger.warning("style transform failed: %s", exc)
        await update.message.reply_text(
            "⚠️ تبدیل لحن ممکن نشد؛ کمی بعد دوباره تلاش کن.",
            reply_markup=_private_back_markup(update),
        )
        return
    await update.message.reply_text(
        f"🎭 نسخهٔ {label}:\n\n{out}", reply_markup=_private_back_markup(update)
    )


def _public_page(deps, name: str) -> str:
    base = deps.settings.webapp.public_url.rstrip("/")
    return f"{base}/{name}.html"


async def _cmd_terms(update, context):
    deps = context.bot_data["deps"]
    text = h.TERMS_TEXT
    if deps.settings.webapp.enabled:
        text += f"\n\nنسخهٔ وب: {_public_page(deps, 'terms')}"
    await update.message.reply_text(text, reply_markup=_private_back_markup(update))


async def _cmd_privacy(update, context):
    deps = context.bot_data["deps"]
    text = h.PRIVACY_TEXT
    if deps.settings.webapp.enabled:
        text += f"\n\nنسخهٔ وب: {_public_page(deps, 'privacy')}"
    await update.message.reply_text(text, reply_markup=_private_back_markup(update))


async def _cmd_support(update, context):
    deps = context.bot_data["deps"]
    body = " ".join(context.args or []) if context.args else ""
    if getattr(deps, "support", None) is None:
        text = await forward_support(deps, context.bot, update.effective_user, body)
        await update.message.reply_text(text, reply_markup=_private_back_markup(update))
        return
    if body.strip():
        text = await submit_user_support(deps, context.bot, update.effective_user, body)
        await update.message.reply_text(text, reply_markup=_private_back_markup(update))
        return
    prompt_text, markup = await support_prompt(deps, update.effective_user.id)
    await update.message.reply_text(prompt_text, reply_markup=markup)


async def _cmd_redeem(update, context):
    deps = context.bot_data["deps"]
    text = await redeem_command(
        deps, update.effective_user, " ".join(context.args or [])
    )
    await update.message.reply_text(text, reply_markup=_private_back_markup(update))


async def _cmd_export(update, context):
    deps = context.bot_data["deps"]
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "🔒 برای امنیت، خروجی داده‌ها فقط در چت خصوصی با ربات فرستاده می‌شود؛ "
            "همین دستور را در گفتگوی خصوصی بزن.",
            reply_markup=_private_back_markup(update),
        )
        return
    try:
        await send_user_export(
            deps,
            context.bot,
            update.effective_chat.id,
            update.effective_user.id,
            aliases=context.bot_data.get("aliases"),
        )
    except Exception as exc:
        logger.warning("export failed: %s", exc)
        await update.message.reply_text(
            "⚠️ ساخت خروجی داده‌ها ممکن نشد؛ کمی بعد دوباره تلاش کن.",
            reply_markup=_private_back_markup(update),
        )


async def _cmd_delete(update, context):
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "🔒 حذف حساب فقط در چت خصوصی با ربات ممکن است؛ همین دستور را در گفتگوی خصوصی بزن.",
            reply_markup=_private_back_markup(update),
        )
        return
    await update.message.reply_text(DELETE_PROMPT_TEXT, reply_markup=delete_confirm_keyboard())


async def _cmd_alias(update, context):
    aliases = context.bot_data.get("aliases")
    if aliases is None:
        await update.message.reply_text(
            "سامانهٔ نام مستعار آماده نیست؛ ربات را ری‌استارت کن.",
            reply_markup=_private_back_markup(update),
        )
        return
    uid = update.effective_user.id
    args = context.args or []
    if not args:
        rows = await aliases.list(uid)
        if not rows:
            await update.message.reply_text(
                "هنوز نام مستعاری نساخته‌ای.\nمثال: /alias علی 6144579221",
                reply_markup=_private_back_markup(update),
            )
            return
        lines = ["🏷 نام‌های مستعار:"] + [f"• {r['alias']} → {r['chat_id']}" for r in rows]
        await update.message.reply_text(
            "\n".join(lines), reply_markup=_private_back_markup(update)
        )
        return
    if args[0].lower() in ("del", "حذف") and len(args) >= 2:
        ok = await aliases.delete(uid, args[1])
        await update.message.reply_text(
            "🗑 حذف شد." if ok else "نام مستعار پیدا نشد.",
            reply_markup=_private_back_markup(update),
        )
        return
    if len(args) < 2:
        await update.message.reply_text(
            "فرمت: /alias <نام> <آیدی عددی>\nحذف: /alias del <نام>",
            reply_markup=_private_back_markup(update),
        )
        return
    try:
        chat_id = int(args[1])
    except ValueError:
        await update.message.reply_text(
            "آیدی باید عددی باشد (مثلاً 6144579221).",
            reply_markup=_private_back_markup(update),
        )
        return
    await aliases.set(uid, args[0], chat_id)
    await update.message.reply_text(
        f"✅ نام «{args[0]}» به {chat_id} وصل شد.",
        reply_markup=_private_back_markup(update),
    )


async def _cmd_new(update, context):
    deps = context.bot_data["deps"]
    text = await h.on_new(deps, update.effective_chat.id)
    await update.message.reply_text(text, reply_markup=_start_kb(deps))


async def _cmd_stop(update, context):
    deps = context.bot_data["deps"]
    chat_id = update.effective_chat.id
    deps.user_state.setdefault(chat_id, {})["stop"] = True
    msg = getattr(update, "effective_message", None) or update.message
    await msg.reply_text("⛔ درخواست توقف ثبت شد.", reply_markup=_private_back_markup(update))


async def _cmd_youtube(update, context):
    deps = context.bot_data["deps"]
    arg = " ".join(context.args) if context.args else None
    await on_youtube_command(
        deps, context.bot, update.effective_chat.id, update.effective_user.id, arg
    )


async def _cmd_summary(update, context):
    chat = update.effective_chat
    if chat.type == "private":
        await update.message.reply_text(
            "📋 دستور /summary فقط در گروه‌ها کار می‌کند؛ آن را در گروه بزن تا پیام‌های ثبت‌شده را خلاصه کنم.",
            reply_markup=_private_back_markup(update),
        )
        return
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if not is_admin(deps.settings, uid):
        allowed = False
        try:
            member = await context.bot.get_chat_member(chat.id, uid)
            status = getattr(member, "status", "")
            status_value = str(getattr(status, "value", status)).lower()
            allowed = status_value in ("administrator", "creator")
        except Exception:
            allowed = False
        if not allowed:
            await update.message.reply_text(
                "⛔ فقط ادمین‌های همین گروه یا مالک ربات می‌توانند خلاصهٔ چت را بگیرند."
            )
            return
    arg = context.args[0] if context.args else None
    try:
        await context.bot.send_chat_action(chat.id, ChatAction.TYPING)
    except Exception:
        pass
    text = await on_summary(deps, chat.id, arg, update.effective_user.id)
    await update.message.reply_text(text)


async def _cmd_memory(update, context):
    deps = context.bot_data["deps"]
    text, markup = await h.on_memory_view(deps, update.effective_user.id)
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_reminders(update, context):
    deps = context.bot_data["deps"]
    text, markup = await on_reminders(deps, update.effective_user.id, context.bot)
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_briefing(update, context):
    deps = context.bot_data["deps"]
    if context.args and context.args[0] == "now":
        sent = await send_briefing(deps, update.effective_user.id, context.bot, force_refresh=True)
        if not sent:
            await update.message.reply_text("⚠️ ساخت Briefing الان ممکن نشد؛ کمی بعد دوباره تلاش کن.")
    else:
        await update.message.reply_text(
            "🌅 Briefing روزانه\n\n"
            "هر روز ساعت ۹:۰۰ به وقت تهران خلاصهٔ شخصی‌شده‌ات می‌آید: "
            "مناسبت‌ها، یادآورها، هوا، بازار و اخبار AI.\n"
            "برای دریافت همین حالا «👁 دریافت Briefing» را بزن یا /briefing now را بفرست.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("👁 دریافت Briefing", callback_data="nav:briefing")],
                    [InlineKeyboardButton("⚙️ تنظیمات Briefing", callback_data="briefing:settings")],
                    back_row(),
                ]
            ),
        )


async def _cmd_tts(update, context):
    deps = context.bot_data["deps"]
    text = " ".join(context.args or []).strip()
    if not text:
        await update.message.reply_text(
            "برای تبدیل متن فارسی به گفتار: /tts سلام، این یک آزمایش است",
            reply_markup=_private_back_markup(update),
        )
        return
    deps.user_state.setdefault(update.effective_user.id, {})["tts_text"] = text
    await update.message.reply_text("مدل یا صدای گوینده را انتخاب کن:", reply_markup=tts_model_keyboard())


async def _cmd_voices(update, context):
    buttons = [
        [InlineKeyboardButton(f"🎙 {label}", callback_data=f"set_voice_name:{filename}")]
        for filename, label in VOICES
    ]
    buttons.append(back_row())
    await update.message.reply_text("صدای پیش‌فرض را انتخاب کن:", reply_markup=InlineKeyboardMarkup(buttons))


async def _cmd_history(update, context):
    deps = context.bot_data["deps"]
    if not is_admin(deps.settings, update.effective_user.id):
        await update.message.reply_text(
            "🕘 تاریخچهٔ صوتی فعلاً فقط برای مالک ربات در دسترس است.",
            reply_markup=_private_back_markup(update),
        )
        return
    await on_history(deps, update.effective_chat.id, context.bot)


async def _cmd_image(update, context):
    deps = context.bot_data["deps"]
    await on_image(deps, update.effective_user.id, update.effective_chat.id, " ".join(context.args or []), context.bot)


async def _cmd_voicestudio(update, context):
    deps = context.bot_data["deps"]
    await on_voice_studio(deps, update.effective_user.id, update.effective_chat.id, context.bot)


async def _cmd_studio(update, context):
    deps = context.bot_data["deps"]
    await on_studio(deps, update.effective_user.id, update.effective_chat.id, context.bot)


async def _cmd_docs(update, context):
    deps = context.bot_data["deps"]
    text, markup = await on_docs(deps, update.effective_user.id)
    await update.message.reply_text(text, reply_markup=markup)


async def _cmd_forgetdoc(update, context):
    deps = context.bot_data["deps"]
    try:
        doc_id = int(context.args[0]) if context.args and context.args[0].isdigit() else None
    except ValueError:
        doc_id = None
    if doc_id is None:
        await update.message.reply_text(
            "استفاده: /forgetdoc <شناسهٔ سند>", reply_markup=_private_back_markup(update)
        )
        return
    ok = await on_forgetdoc(deps, doc_id, update.effective_user.id)
    await update.message.reply_text(
        "🗑 سند حذف شد." if ok else "سند پیدا نشد.",
        reply_markup=_private_back_markup(update),
    )


async def _journal_media(context, update, kind: str, meta: str, caption: str = "") -> None:
    """ثبت رسانه‌های گروه در ژورنال تا ابزار get_recent_media بتواند ببیند."""
    if update.effective_chat.type == "private":
        return
    journal = context.bot_data.get("journal")
    if journal is None:
        return
    user = update.effective_user
    try:
        await journal.record(
            update.effective_chat.id,
            update.message.message_id,
            (user.full_name if user else "") or "",
            caption,
            user_id=user.id if user else 0,
            kind=kind,
            meta=meta or "",
        )
    except Exception as exc:
        logger.debug("journal media record failed: %s", exc)


async def _on_photo(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    state = deps.user_state.get(uid, {})
    if update.effective_chat.type != "private" and update.message.photo:
        await _journal_media(context, update, "photo", update.message.photo[-1].file_id, update.message.caption or "")
    if not update.message.photo:
        await update.message.reply_text(
            "🖼 عکسی در پیام پیدا نشد.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    photo = update.message.photo[-1]
    if (getattr(photo, "file_size", None) or 0) > MAX_PHOTO_BYTES:
        if state.get("awaiting_image_edit"):
            state.pop("awaiting_image_edit", None)
        await update.message.reply_text(
            "🖼 حجم عکس بیش از حد مجاز (۵ مگابایت) است؛ عکس کوچک‌تری بفرست.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    if not state.get("awaiting_image_edit"):
        tg_file = await photo.get_file()
        if (getattr(tg_file, "file_size", None) or 0) > MAX_PHOTO_BYTES:
            await update.message.reply_text(
                "🖼 حجم عکس بیش از حد مجاز (۵ مگابایت) است؛ عکس کوچک‌تری بفرست.",
                reply_markup=back_markup_for(update.effective_chat.id),
            )
            return
        data = bytes(await tg_file.download_as_bytearray())
        if len(data) > MAX_PHOTO_BYTES:
            await update.message.reply_text(
                "🖼 حجم عکس بیش از حد مجاز (۵ مگابایت) است؛ عکس کوچک‌تری بفرست.",
                reply_markup=back_markup_for(update.effective_chat.id),
            )
            return
        caption = (update.message.caption or "").strip() or "این عکس را تحلیل کن."
        encoded = base64.b64encode(data).decode("ascii")
        content = [
            {"type": "text", "text": caption},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
        ]
        await h.on_text(
            deps, update.effective_chat.id, uid, caption, context.bot, content=content
        )
        return
    from pathlib import Path
    from uuid import uuid4

    path = Path("data/tmp") / f"{uuid4().hex}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    tg_file = await photo.get_file()
    if (getattr(tg_file, "file_size", None) or 0) > MAX_PHOTO_BYTES:
        state.pop("awaiting_image_edit", None)
        await update.message.reply_text(
            "🖼 حجم عکس بیش از حد مجاز (۵ مگابایت) است؛ عکس کوچک‌تری بفرست.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    await tg_file.download_to_drive(path)
    state.pop("awaiting_image_edit", None)
    try:
        await on_image_edit(
        deps,
        uid,
        update.effective_chat.id,
        path.read_bytes(),
        (update.message.caption or "").strip() or state.pop("image_edit_preset", None) or "",
        context.bot,
    )
    finally:
        path.unlink(missing_ok=True)
async def _on_document(update, context):
    from pathlib import Path
    from uuid import uuid4

    deps = context.bot_data["deps"]
    doc = update.message.document
    if update.effective_chat.type != "private":
        await _journal_media(context, update, "document", doc.file_id, update.message.caption or doc.file_name or "")
    if doc.file_size and doc.file_size > 20 * 1024 * 1024:
        await update.message.reply_text(
            "📚 حجم فایل بیشتر از ۲۰ مگابایت است؛ لطفاً فایل کوچک‌تری بفرست.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    allowed = True
    retry_after = 0
    if not deps.settings.bot.unlimited and update.effective_user.id not in deps.settings.bot.admin_ids:
        allowed, retry_after = deps.cost_limiter.check(update.effective_user.id)
    if not allowed:
        await update.message.reply_text(
            f"⏳ سهمیهٔ پردازش فایل فعلاً پر است؛ حدود {retry_after} ثانیه بعد دوباره تلاش کن.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    tg_file = await doc.get_file()
    safe_name = Path(doc.file_name or "document").name
    path = Path("data/tmp") / f"{uuid4().hex}_{safe_name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    await tg_file.download_to_drive(path)
    try:
        await on_document(deps, update.effective_user.id, update.effective_chat.id, path, context.bot)
    finally:
        path.unlink(missing_ok=True)


async def _cmd_settings(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    await update.message.reply_text(
        await _settings_text(deps, uid),
        reply_markup=await _settings_keyboard(deps, uid),
    )


async def _cmd_help(update, context):
    deps = context.bot_data["deps"]
    await update.message.reply_text(h.HELP_TEXT, reply_markup=_start_kb(deps))


async def _cmd_status(update, context):
    deps = context.bot_data["deps"]
    if not is_admin(deps.settings, update.effective_user.id):
        await update.message.reply_text("⛔ فقط مالک")
        return
    await update.message.reply_text(await h.on_status(deps))


async def _cmd_audit(update, context):
    deps = context.bot_data["deps"]
    if not is_admin(deps.settings, update.effective_user.id):
        await update.message.reply_text("⛔ فقط مالک")
        return
    audit = AuditLog(actions_db_path(deps.settings))
    rows = await audit.recent(10)
    if not rows:
        await update.message.reply_text("هنوز اکشنی ثبت نشده است.")
        return
    import time

    lines = [
        f"• {r['action']} ← {r['target']} | {r['result']} | {time.strftime('%H:%M', time.localtime(r['ts']))}"
        for r in rows
    ]
    await update.message.reply_text("📜 آخرین اکشن‌ها:\n" + "\n".join(lines))


async def _cmd_admin(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if not is_staff(deps.settings, uid):
        await update.message.reply_text(
            "⛔ فقط ادمین یا پشتیبان ربات می‌توانند از پنل مدیریت استفاده کنند.",
            reply_markup=_private_back_markup(update),
        )
        return
    clear_admin_pending(deps, uid)
    role = "admin" if is_admin(deps.settings, uid) else "support"
    await update.message.reply_text(
        await panel_text(deps), reply_markup=admin_keyboard(role)
    )


async def _cmd_cancel(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    clear_admin_pending(deps, uid)
    state = deps.user_state.setdefault(uid, {})
    for flag in (
        "awaiting_tts",
        "awaiting_image",
        "awaiting_youtube",
        "awaiting_stt_text",
        "awaiting_image_edit",
        "awaiting_payment_track",
        "awaiting_promo_code",
    ):
        state.pop(flag, None)
    await update.message.reply_text(
        "❎ هر عملیات در انتظار لغو شد.",
        reply_markup=_private_back_markup(update),
    )


async def _cmd_voice(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if not context.args:
        mode = h.voice_mode_of(deps, uid)
        await update.message.reply_text(
            f"🎙 حالت فعلی: {mode}\nبرای تغییر: /voice off (فقط متن) · /voice auto (ویس↔صدا) · /voice on (همیشه صوتی)",
            reply_markup=await _settings_keyboard(deps, uid),
        )
        return
    ok = await h.on_settings_toggle(deps, context.args[0], uid)
    if ok:
        await update.message.reply_text(
            f"🎙 حالت پاسخ صوتی روی «{context.args[0]}» تنظیم شد.",
            reply_markup=await _settings_keyboard(deps, uid),
        )
    else:
        await update.message.reply_text(
            "حالت نامعتبر — یکی از off / on / auto را بفرست.",
            reply_markup=_private_back_markup(update),
        )


async def _on_voice(update, context):
    from pathlib import Path
    from uuid import uuid4

    from agenttg.telegram.voice_handlers import on_voice

    deps = context.bot_data["deps"]
    media = update.message.voice or update.message.audio
    if update.effective_chat.type != "private":
        kind = "voice" if update.message.voice else "audio"
        await _journal_media(context, update, kind, media.file_id, update.message.caption or "")
    if (getattr(media, "file_size", None) or 0) > MAX_AUDIO_BYTES:
        await update.message.reply_text(
            "🎙 حجم فایل صوتی بیش از ۲۰ مگابایت است؛ فایل کوچک‌تری بفرست.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    tg_file = await media.get_file()
    if (getattr(tg_file, "file_size", None) or 0) > MAX_AUDIO_BYTES:
        await update.message.reply_text(
            "🎙 حجم فایل صوتی بیش از ۲۰ مگابایت است؛ فایل کوچک‌تری بفرست.",
            reply_markup=back_markup_for(update.effective_chat.id),
        )
        return
    path = Path("data/tmp") / f"{uuid4().hex}.ogg"
    path.parent.mkdir(parents=True, exist_ok=True)
    await tg_file.download_to_drive(path)
    try:
        await on_voice(deps, update.effective_chat.id, update.effective_user.id, path, context.bot)
    finally:
        path.unlink(missing_ok=True)


async def _cmd_model(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if context.args and is_admin(deps.settings, uid):
        await update.message.reply_text(
            await h.on_model_set(deps, context.args[0], uid),
            reply_markup=_private_back_markup(update),
        )
        return
    prefs = await _prefs(deps, uid)
    text = "🤖 مدل شخصی تو\n\nمدلی که دوست داری گفتگوها باهاش انجام شوند را انتخاب کن (فقط برای خودت ذخیره می‌شود):"
    if is_admin(deps.settings, uid):
        text += "\n\nمالک: برای تغییر مدل سراسری ربات بنویس /model <provider:model>"
    elif context.args:
        text += "\n\nتغییر مدل سراسری فقط مخصوص مالک است؛ مدل شخصی‌ات را از همین‌جا انتخاب کن:"
    await update.message.reply_text(
        text,
        reply_markup=model_picker_keyboard(h.user_model_options(deps.settings), prefs["model_spec"]),
    )


async def _on_text(update, context):
    deps = context.bot_data["deps"]
    message = getattr(update, "effective_message", None) or getattr(update, "message", None)
    if message is None or not message.text:
        return
    text = message.text
    user = update.effective_user
    if user is None:
        return
    uid = user.id
    if update.effective_chat.type == "private":
        if deps.user_state.get(uid, {}).get("awaiting_support_message"):
            reply = await handle_ticket_input(deps, context.bot, user, text)
            await message.reply_text(reply, reply_markup=InlineKeyboardMarkup([back_row()]))
            return
        handled_admin = await handle_admin_text(
            deps,
            context.bot,
            uid,
            update.effective_chat.id,
            text,
            aliases=context.bot_data.get("aliases"),
        )
        if handled_admin is not None:
            if isinstance(handled_admin, tuple):
                reply_text, reply_markup = handled_admin
            else:
                role = "admin" if is_admin(deps.settings, uid) else "support"
                reply_text, reply_markup = handled_admin, admin_keyboard(role)
            await message.reply_text(reply_text, reply_markup=reply_markup)
            return
        handled_support = await handle_support_reply_to_message(
            deps, context.bot, user, message
        )
        if handled_support is not None:
            await message.reply_text(
                handled_support, reply_markup=InlineKeyboardMarkup([back_row()])
            )
            return
    if update.effective_chat.type == "private" and deps.user_state.get(uid, {}).get(
        "awaiting_payment_track"
    ):
        reply = await on_pending_payment_track(deps, uid, text, context.bot)
        await message.reply_text(reply, reply_markup=InlineKeyboardMarkup([back_row()]))
        return
    if update.effective_chat.type == "private" and deps.user_state.get(uid, {}).get(
        "awaiting_promo_code"
    ):
        reply_text, reply_markup = await on_promo_code_input(deps, uid, text)
        await message.reply_text(reply_text, reply_markup=reply_markup)
        return
    if deps.user_state.get(uid, {}).get("awaiting_tts"):
        deps.user_state[uid]["tts_text"] = text
        await on_pending_tts(deps, uid, context.bot, update.effective_chat.id)
        return
    if deps.user_state.get(uid, {}).get("awaiting_image"):
        deps.user_state[uid]["image_prompt"] = text
        await on_pending_image(deps, uid, context.bot, update.effective_chat.id)
        return
    if deps.user_state.get(uid, {}).get("awaiting_youtube"):
        await on_youtube_text(deps, context.bot, update.effective_chat.id, uid, text)
        return
    if update.effective_chat.type == "private":
        yt_link = extract_youtube_link(text)
        if yt_link and len(text.replace(yt_link, "").strip()) <= 40:
            await on_youtube_link_detected(deps, context.bot, update.effective_chat.id, uid, text)
            return
        link = extract_http_link(text)
        if link and len(text.replace(link, "").strip()) <= 40:
            await on_link_detected(deps, context.bot, update.effective_chat.id, uid, link)
            return
    pending = await h.on_memory_text(deps, uid, text)
    if pending is not None:
        await message.reply_text(pending)
        return
    if update.effective_chat.type != "private":
        journal = context.bot_data.get("journal")
        if journal is not None:
            try:
                await journal.record(
                    update.effective_chat.id, message.message_id,
                    update.effective_user.full_name or "", text,
                    user_id=update.effective_user.id,
                )
            except Exception as exc:
                logger.debug("journal text record failed: %s", exc)
        bot_username = context.bot.username
        mentioned = bool(bot_username) and f"@{bot_username}" in text
        replied_to_bot = (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.id == context.bot.id
        )
        if not (mentioned or replied_to_bot):
            return  # در گروه فقط منشن/ریپلای — الگوی Mira
        if mentioned:
            text = text.replace(f"@{bot_username}", "").strip()
        sender = update.effective_user.full_name or update.effective_user.first_name
        text = f"{sender}: {text}"
    await h.on_text(deps, update.effective_chat.id, update.effective_user.id, text, context.bot)


async def _safe_edit(query, text: str, reply_markup=None, **kwargs) -> bool:
    """ویرایش امن منوها؛ موفقیت را برمی‌گرداند تا فراخواننده بتواند پیام تازه بفرستد.

    روی «تغییر نکرده» فقط کیبورد را جداگانه اعمال می‌کند؛ روی خطاهای شبکه/تلگرام
    به‌جای پرتاب خطا False برمی‌گرداند تا مسیرهای بازگشت گیر نکنند.
    """
    try:
        if kwargs:
            await query.edit_message_text(text, reply_markup=reply_markup, **kwargs)
        else:
            await query.edit_message_text(text, reply_markup=reply_markup)
        return True
    except BadRequest as exc:
        message = str(exc).lower()
        uneditable = (
            "there is no text in the message to edit",
            "message to edit not found",
            "message not found",
            "message_id_invalid",
            "message can't be edited",
            "message can't be deleted",
        )
        if any(token in message for token in uneditable):
            return False
        if "message is not modified" not in message:
            raise
        if reply_markup is not None:
            try:
                await query.edit_message_reply_markup(reply_markup=reply_markup)
                return True
            except Exception as exc2:
                logger.debug("markup-only edit failed: %s", exc2)
        return False
    except TelegramError as exc:
        logger.debug("menu edit failed: %s", exc)
        return False


async def _on_callback(update, context):
    query = update.callback_query
    data = query.data or ""
    if data.startswith("research:") and not data.startswith("research:fast"):
        ack_text = "🔍 در حال تحقیق…"
    elif data == "briefing:refresh":
        ack_text = "⏳ در حال به‌روزرسانی Briefing…"
    elif data == "nav:briefing":
        ack_text = "⏳ در حال آماده‌سازی Briefing…"
    else:
        ack_text = None
    try:
        if ack_text:
            await query.answer(ack_text)
        else:
            await query.answer()
    except Exception as exc:
        logger.debug("callback answer failed (stale query?): %s", exc)
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    chat_id = update.effective_chat.id if update.effective_chat is not None else update.effective_user.id

    if data == "nav:start" or data == "noop:chat":
        if getattr(query, "inline_message_id", None):
            username = getattr(context.bot, "username", None)
            await _safe_edit(
                query,
                "🏠 منوی اصلی در چت خصوصی ربات فرستاده شد؛ از دکمهٔ زیر ادامه بده.",
                reply_markup=panel_keyboard(username),
            )
            try:
                await context.bot.send_message(uid, h.START_TEXT, reply_markup=_start_kb(deps))
            except Exception as exc:
                logger.debug("inline nav private menu failed: %s", exc)
        else:
            edited = await _safe_edit(query, h.START_TEXT, reply_markup=_start_kb(deps, chat_id))
            if not edited:
                await context.bot.send_message(
                    chat_id, h.START_TEXT, reply_markup=_start_kb(deps, chat_id)
                )
    elif data == "nav:home_send":
        # پیام جدید بفرست تا متن پاسخ اصلی حفظ شود و کاربر برای برگشت گم نشود
        if chat_id > 0:
            await context.bot.send_message(chat_id, h.START_TEXT, reply_markup=_start_kb(deps))
        else:
            await context.bot.send_message(
                chat_id,
                h.START_TEXT,
                reply_markup=panel_keyboard(getattr(context.bot, "username", None)),
            )
    elif data == "nav:new_send":
        text = await h.on_new(deps, chat_id)
        markup = (
            _start_kb(deps)
            if chat_id > 0
            else panel_keyboard(getattr(context.bot, "username", None))
        )
        await context.bot.send_message(chat_id, text, reply_markup=markup)
    elif data == "nav:weekly":
        await _safe_edit(
            query,
            await h.on_weekly(deps, uid),
            reply_markup=InlineKeyboardMarkup([back_row()]),
        )
    elif data == "nav:support_send":
        if getattr(deps, "support", None) is not None:
            prompt_text, prompt_markup = await support_prompt(deps, uid)
            await _safe_edit(query, prompt_text, reply_markup=prompt_markup)
        else:
            await _safe_edit(
                query,
                "📩 پشتیبانی و بازخورد\n\n"
                "متن پیامت را بعد از این دستور بفرست:\n/support <متن پیام>\n\n"
                "برای حذف فوری حساب و داده‌هایت /delete را بزن (فقط چت خصوصی)؛ "
                "اگر سؤال یا مشکلی داری همین‌جا پیام بده.",
                reply_markup=InlineKeyboardMarkup([back_row()]),
            )
    elif data == "nav:export_send":
        if chat_id > 0:
            try:
                await send_user_export(
                    deps,
                    context.bot,
                    chat_id,
                    uid,
                    aliases=context.bot_data.get("aliases"),
                )
            except Exception as exc:
                logger.warning("export callback failed: %s", exc)
                await _safe_edit(
                    query,
                    "⚠️ ساخت خروجی ممکن نشد؛ کمی بعد دوباره تلاش کن.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
        else:
            await _safe_edit(
                query,
                "🔒 خروجی داده‌ها فقط در چت خصوصی فرستاده می‌شود.",
                reply_markup=InlineKeyboardMarkup([back_row()]),
            )
    elif data in ("account:delete", "account:delete:confirm", "account:delete:cancel"):
        is_private_chat = getattr(update.effective_chat, "type", None) == "private"
        if data == "account:delete":
            if not is_private_chat:
                await _safe_edit(
                    query,
                    "🔒 حذف حساب فقط در چت خصوصی با ربات ممکن است؛ همین دکمه را در گفتگوی خصوصی بزن.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
            else:
                await _safe_edit(
                    query, DELETE_PROMPT_TEXT, reply_markup=delete_confirm_keyboard()
                )
        elif data == "account:delete:cancel":
            await _safe_edit(
                query,
                "لغو شد؛ داده‌هایت دست‌نخورده ماند.\n\n" + await _settings_text(deps, uid),
                reply_markup=await _settings_keyboard(deps, uid),
            )
        elif not is_private_chat:
            await _safe_edit(
                query,
                "🔒 حذف حساب فقط در چت خصوصی با ربات ممکن است.",
                reply_markup=InlineKeyboardMarkup([back_row()]),
            )
        else:
            try:
                counts = await erase_user_data(
                    deps,
                    uid,
                    aliases=context.bot_data.get("aliases"),
                    ledger_reason="self:delete",
                )
            except Exception as exc:
                logger.warning("self delete failed for %s: %s", uid, exc)
                await _safe_edit(
                    query,
                    "⚠️ حذف حساب الان ممکن نشد؛ کمی بعد دوباره تلاش کن یا از /support پیام بده.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
                return
            await _safe_edit(
                query,
                delete_done_text(counts),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("🏠 شروع دوباره", callback_data="nav:start")]]
                ),
            )
    elif data == "yt:new":
        deps.user_state.setdefault(uid, {})["awaiting_youtube"] = True
        await _safe_edit(
            query,
            "📺 خلاصهٔ یوتیوب\n\nلینک ویدیوی یوتیوب را بفرست تا از روی زیرنویس، "
            "خلاصه‌ای فارسی و ساخت‌یافته بسازم.\nمثال: https://youtu.be/dQw4w9WgXcQ",
            reply_markup=youtube_input_keyboard(),
        )
    elif data.startswith(("yt:go:", "yt:retry:", "yt:standard:", "yt:short:", "yt:full:", "yt:timed:")):
        parts = data.split(":", 2)
        action = parts[1] if len(parts) > 1 else "go"
        video_id = parts[2] if len(parts) > 2 else ""
        style = "standard" if action in ("go", "retry") else action
        edit_id = None
        if getattr(query, "message", None) is not None:
            edit_id = getattr(query.message, "message_id", None)
        await handle_youtube_summarize(
            deps, context.bot, chat_id, uid, video_id, style, edit_message_id=edit_id
        )
    elif data.startswith("inline:show"):
        job_id = data.split(":", 2)[2] if data.count(":") >= 2 else ""
        if not job_id:
            jobs = deps.user_state.get(uid, {}).get("inline_jobs", {})
            job_id = next(reversed(jobs), "")
        await on_inline_show(deps, job_id, uid, query, context.bot)
    elif data == "nav:chat":
        await _safe_edit(
            query,
            "💬 فقط پیامت را بفرست — همین‌جا مستقیم به هوش مصنوعی می‌رسد.\n"
            "مثلاً: «آخرین خبرهای AI رو با منبع بگو» یا «یادت باشه قهوه دوست دارم».\n"
            "برای شروع صوتی، یک ویس کوتاه بفرست.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🆕 گفتگوی جدید", callback_data="nav:new_send")],
                    back_row(),
                ]
            ),
        )
    elif data == "nav:research":
        fast = bool(deps.user_state.setdefault(uid, {}).get("research_fast"))
        await _safe_edit(
            query,
            "🔍 تحقیق سریع\n\n"
            "یک موضوع را انتخاب کن تا با جستجوی زنده، پاسخ کوتاه و منبع‌دار آماده کنم؛ "
            "یا موضوع خودت را بنویس.\n"
            "«حالت سریع» یعنی پاسخ با مدل کمکی (سبک‌تر و سریع‌تر).",
            reply_markup=research_keyboard(fast=fast),
        )
    elif data.startswith("quick:"):
        parts = data.split(":", 2)
        topic = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else ""
        text, markup = await live_topic_reply(deps, topic, arg)
        await _safe_edit(query, text, reply_markup=markup)
    elif data.startswith("research:"):
        parts = data.split(":")
        mode = parts[1] if len(parts) > 1 else "q"
        if mode == "fast":
            state = deps.user_state.setdefault(uid, {})
            state["research_fast"] = not state.get("research_fast", False)
            await _safe_edit(
                query,
                "🔍 تحقیق سریع\n\n"
                "یک موضوع را انتخاب کن تا با جستجوی زنده، پاسخ کوتاه و منبع‌دار آماده کنم؛ "
                "یا موضوع خودت را بنویس.\n"
                "«حالت سریع» یعنی پاسخ با مدل کمکی (سبک‌تر و سریع‌تر).",
                reply_markup=research_keyboard(fast=bool(state["research_fast"])),
            )
        else:
            try:
                idx = int(parts[2])
            except (ValueError, IndexError):
                idx = -1
            if 0 <= idx < len(RESEARCH_PRESETS):
                label, preset_prompt = RESEARCH_PRESETS[idx]
                await _safe_edit(
                    query,
                    f"🔍 در حال تحقیق دربارهٔ {label}…\n\n"
                    "در حال جستجو در منابع زنده و آماده‌سازی پاسخ کوتاه؛ چند لحظه صبر کن.",
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [InlineKeyboardButton("⛔ توقف", callback_data="stop:gen")],
                            back_row(),
                        ]
                    ),
                )
                fast = mode == "f"
                result = await rh.on_research(
                    deps,
                    chat_id,
                    uid,
                    preset_prompt,
                    context.bot,
                    fast=fast,
                )
                # پنل نباید با دکمهٔ «توقف» بی‌اثر رها شود؛ بعد از پایان به منوی تحقیق برگرد
                state = deps.user_state.setdefault(uid, {})
                intro = (
                    "✅ تحقیق آماده شد و پاسخ در پیام جدید فرستاده شد."
                    if result
                    else "🔍 تحقیق سریع"
                )
                await _safe_edit(
                    query,
                    f"{intro}\n\n"
                    "یک موضوع دیگر انتخاب کن یا موضوع خودت را بنویس؛ "
                    "یا با دکمهٔ بازگشت به منوی اصلی برگرد.",
                    reply_markup=research_keyboard(fast=bool(state.get("research_fast"))),
                )
    elif data == "nav:reminders":
        text, markup = await on_reminders(deps, uid, context.bot)
        await _safe_edit(query, text, reply_markup=markup)
    elif data == "nav:briefing":
        await _show_briefing(query, deps, uid, chat_id, context, force_refresh=False)
    elif data == "briefing:refresh":
        state = deps.user_state.setdefault(uid, {})
        now_ts = time.time()
        last_ts = float(state.get("briefing_refresh_ts") or 0)
        force = (now_ts - last_ts) >= 8
        if force:
            state["briefing_refresh_ts"] = now_ts
        await _show_briefing(query, deps, uid, chat_id, context, force_refresh=force)
    elif data == "briefing:settings":
        panel_text, panel_markup = await _briefing_panel(deps, uid)
        await _safe_edit(query, panel_text, reply_markup=panel_markup)
    elif data == "brset:preview":
        sent = await send_briefing(deps, uid, context.bot)
        panel_text, panel_markup = await _briefing_panel(deps, uid)
        prefix = (
            "✅ پیش‌نمایش Briefing در پیام جدید فرستاده شد.\n\n"
            if sent
            else "⚠️ ارسال پیش‌نمایش ممکن نشد؛ کمی بعد دوباره تلاش کن.\n\n"
        )
        await _safe_edit(query, prefix + panel_text, reply_markup=panel_markup)
    elif data.startswith("brset:"):
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        value = parts[2] if len(parts) > 2 else ""
        if action == "toggle" and value:
            await toggle_briefing_section(deps, uid, value)
        elif action == "news":
            await cycle_briefing_news_count(deps, uid)
        elif action == "city":
            await cycle_briefing_city(deps, uid)
        elif action == "master":
            await set_briefing_enabled(deps, uid, value != "off")
        elif action == "reset":
            await reset_briefing_prefs(deps, uid)
        panel_text, panel_markup = await _briefing_panel(deps, uid)
        await _safe_edit(query, panel_text, reply_markup=panel_markup)
    elif data == "nav:docs":
        text, _ = await on_docs(deps, uid)
        await _safe_edit(query, text, reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "vstudio:open":
        await on_voice_studio(deps, uid, chat_id, context.bot)
    elif data.startswith("vstudio:"):
        key = data.split(":", 1)[1]
        state = deps.user_state.setdefault(uid, {})
        if key == "history":
            text, markup = await voice_assets_view(deps, uid)
            await _safe_edit(query, text, reply_markup=markup)
        elif key == "regen":
            studio = voice_studio_state(deps, uid)
            last_text = studio.get("last_text") or ""
            if last_text:
                await on_tts(deps, uid, chat_id, last_text, studio["model"], studio["voice"], context.bot)
            await _safe_edit(query, voice_studio_text(state), reply_markup=voice_studio_keyboard(state))
        elif key == "send_stt":
            transcript = state.pop("last_stt_text", None)
            if transcript:
                mode = h.voice_mode_of(deps, uid)
                final_text = await h.on_text(
                    deps, chat_id, uid, transcript, context.bot, stream_text=mode != "on"
                )
                if final_text and mode in ("on", "auto"):
                    from agenttg.telegram.voice_handlers import send_voice_reply

                    await send_voice_reply(deps, chat_id, uid, final_text, context.bot)
                await _safe_edit(
                    query,
                    "💬 متن ویس به گفتگو فرستاده شد.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
            else:
                await _safe_edit(
                    query,
                    "🎙 متنی برای ارسال نیست؛ اول از «ویس → متن» یک ویس بفرست.",
                    reply_markup=voice_studio_keyboard(state),
                )
        elif key == "stt":
            await on_voice_studio_stt(deps, uid, context.bot)
            await _safe_edit(query, "🎙 ویس کوتاه بفرست تا متن آن را نشان دهم.", reply_markup=voice_studio_keyboard(state))
        elif key == "tts":
            await on_voice_studio_generate(deps, uid, context.bot)
            await _safe_edit(query, "🗣 متن فارسی را بفرست تا به صدا تبدیل کنم.", reply_markup=voice_studio_keyboard(state))
        else:
            await on_voice_studio_set(deps, uid, key, context.bot)
            await _safe_edit(query, voice_studio_text(state), reply_markup=voice_studio_keyboard(state))
    elif data.startswith("vasset:"):
        parts = data.split(":", 2)
        action = parts[1] if len(parts) > 1 else ""
        asset_id = parts[2] if len(parts) > 2 else ""
        if action == "play":
            sent = await send_voice_asset(deps, uid, chat_id, asset_id, context.bot)
            if not sent:
                await _safe_edit(
                    query,
                    "⚠️ این فایل صوتی پیدا نشد یا حذف شده است.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
        elif action == "del":
            if deps.voice_assets is not None:
                await deps.voice_assets.delete(uid, asset_id)
            text, markup = await voice_assets_view(deps, uid)
            await _safe_edit(query, text, reply_markup=markup)
    elif data.startswith("imgallery:"):
        key = data.split(":", 1)[1]
        if key == "open":
            gallery_text, gallery_markup = await image_gallery_view(deps, uid)
            await _safe_edit(query, gallery_text, reply_markup=gallery_markup)
        elif key.startswith("view:"):
            sent = await send_image_asset(deps, uid, chat_id, key.split(":", 1)[1], context.bot)
            if not sent:
                await _safe_edit(
                    query,
                    "⚠️ این تصویر پیدا نشد یا حذف شده است.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
        elif key.startswith("del:"):
            assets = getattr(deps, "image_assets", None)
            if assets is not None:
                await assets.delete(uid, key.split(":", 1)[1])
            gallery_text, gallery_markup = await image_gallery_view(deps, uid)
            await _safe_edit(query, gallery_text, reply_markup=gallery_markup)
    elif data.startswith("istudio:"):
        key = data.split(":", 1)[1]
        if key == "generate":
            await on_istudio_generate(deps, uid, context.bot)
            await _safe_edit(query, "🎬 فقط توصیف تصویر را بفرست تا بسازم.", reply_markup=InlineKeyboardMarkup([back_row()]))
        elif key == "edit":
            await on_image_edit_request(deps, uid, context.bot)
            await _safe_edit(query, "🖼 عکست را بفرست و در caption بگو چطور ویرایش کنم.", reply_markup=InlineKeyboardMarkup([back_row()]))
        elif key == "styletransfer":
            await on_istudio_styletransfer(deps, uid)
            await _safe_edit(
                query,
                "🎭 عکست را بفرست تا با سبک و نور منتخب استودیو بازطراحی‌اش کنم؛ سوژه و ترکیب حفظ می‌شود. (برای ویرایش دلخواه، در کپشن عکس بنویس چه می‌خواهی.)",
                reply_markup=InlineKeyboardMarkup([back_row()]),
            )
        elif key == "home":
            state = deps.user_state.setdefault(uid, {}).get("studio", DEFAULT_STUDIO)
            await _safe_edit(query, istudio_text(state), reply_markup=istudio_keyboard(state))
        elif key.startswith("pick:"):
            field = key.split(":", 1)[1]
            studio_state = deps.user_state.setdefault(uid, {}).get("studio", DEFAULT_STUDIO)
            await _safe_edit(
                query, picker_text(field), reply_markup=picker_keyboard(studio_state, field)
            )
        else:
            await on_istudio_set(deps, uid, key, context.bot)
            state = deps.user_state.setdefault(uid, {}).get("studio", DEFAULT_STUDIO)
            await _safe_edit(query, istudio_text(state), reply_markup=istudio_keyboard(state))
    elif data == "nav:tts":
        await _safe_edit(
            query,
            "🎙 دو کار جداگانه:\n"
            "• ویس → متن: /voice auto و سپس ویس بفرست\n"
            "• متن → صدا: /tts متن فارسی",
            reply_markup=voice_choice_keyboard(),
        )
    elif data == "nav:economy":
        text, markup = await on_buy(deps, uid)
        balance = await deps.credits.balance(uid) if deps.credits is not None else 0
        await _safe_edit(
            query,
            f"{text}\n\n⭐ موجودی فعلی: {h._fa_num(balance)} اعتبار",
            reply_markup=markup,
        )
    elif data == "nav:settings":
        await _safe_edit(query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data == "nav:memory":
        text, markup = await h.on_memory_view(deps, uid)
        await _safe_edit(query, text, reply_markup=markup)
    elif data == "nav:help":
        await _safe_edit(query, h.HELP_TEXT, reply_markup=_start_kb(deps))
    elif data == "nav:model":
        await _safe_edit(query, "🤖 مدل سراسری (فقط مالک): /model <provider:model>\nمثلاً /model 1xai:gpt-4o-mini\nمدل شخصی هر کاربر از دکمهٔ «مدل من» در تنظیمات عوض می‌شود.", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data.startswith("set_voice:"):
        mode = data.split(":", 1)[1]
        await h.on_settings_toggle(deps, mode, uid)
        await _safe_edit(query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data.startswith("set_lang:"):
        language = data.split(":", 1)[1]
        if language in ("fa", "en"):
            deps.user_state.setdefault(uid, {})["language"] = language
            if deps.settings_store is not None:
                await deps.settings_store.set(uid, language=language)
        await _safe_edit(query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data.startswith("set_briefing:"):
        value = "off" if data.split(":", 1)[1] == "off" else "on"
        await set_briefing_enabled(deps, uid, value == "on")
        await _safe_edit(query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data.startswith("forget:"):
        await h.on_forget(deps, data.split(":", 1)[1], uid)
        text, markup = await h.on_memory_view(deps, uid)
        await _safe_edit(query, text, reply_markup=markup)
    elif data == "retry:last":
        last = deps.user_state.get(chat_id, {}).get("last_failed_text")
        if last:
            await h.on_text(deps, chat_id, uid, last, context.bot)
    elif data.startswith("cancel_reminder:"):
        try:
            reminder_id = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            await _safe_edit(
                query,
                "⚠️ درخواست نامعتبر است.",
                reply_markup=InlineKeyboardMarkup([back_row()]),
            )
            return
        ok = await on_cancel_reminder(deps, reminder_id, uid)
        text, markup = await on_reminders(deps, uid, context.bot)
        prefix = "🗑 حذف شد.\n\n" if ok else "یادآور پیدا نشد.\n\n"
        await _safe_edit(query, prefix + text, reply_markup=markup)
    elif data == "voice:stt":
        await _safe_edit(query, "🎙 ویس کوتاه بفرست تا متن آن را نشان دهم. سپس در همان چت گفتگو را ادامه میدهیم.", reply_markup=voice_choice_keyboard())
    elif data == "voice:tts":
        state = deps.user_state.setdefault(uid, {})
        state["awaiting_tts"] = True
        state.pop("awaiting_image", None)
        await _safe_edit(query, "🗣 متن فارسی را بفرست تا به صدا تبدیل کنم.", reply_markup=voice_choice_keyboard())
    elif data == "tts:text":
        state = deps.user_state.setdefault(uid, {})
        state["awaiting_tts"] = True
        state.pop("awaiting_image", None)
        await _safe_edit(query, "🗣 متن فارسی را بفرست تا به صدا تبدیل کنم.", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "image:text":
        state = deps.user_state.setdefault(uid, {})
        state["awaiting_image"] = True
        state.pop("awaiting_tts", None)
        await _safe_edit(query, "🎨 توصیف تصویر را بفرست تا بسازم.", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "docs:upload":
        await _safe_edit(query, "📚 PDF، TXT یا DOCX بفرست تا ذخیره و قابل جستجو شود.\nسپس بپرس: «در سند چه آمده؟»", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "studio:open":
        await on_studio(deps, uid, chat_id, context.bot)
    elif data.startswith("studio:"):
        key = data.split(":", 1)[1]
        if key == "generate":
            await on_studio_generate(deps, uid, context.bot)
            await _safe_edit(query, "🎬 فقط توصیف تصویر را بفرست تا بسازم.", reply_markup=InlineKeyboardMarkup([back_row()]))
        else:
            await on_studio_set(deps, uid, key, None, context.bot)
            state = deps.user_state.setdefault(uid, {})
            await _safe_edit(query, studio_text(state), reply_markup=studio_keyboard(state))
    elif data.startswith("job:cancel:"):
        job_id = data.split(":", 2)[2]
        deps.user_state.setdefault(uid, {}).setdefault("jobs", {}).setdefault(job_id, {})["cancelled"] = True
        await _safe_edit(query, "⛔ لغو درخواست شد. عملیات در نزدیکترین مرحله متوقف میشود.", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "mem:add":
        deps.user_state.setdefault(uid, {})["awaiting_memory"] = True
        await _safe_edit(query, "🧠 واقعیت جدید را بنویس تا در حافظه ذخیره کنم.", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data.startswith("tts:model:") or data.startswith("tts:voice:"):
        text = deps.user_state.get(uid, {}).get("tts_text")
        if not text:
            await _safe_edit(query, "⏳ اول متن فارسی را بفرست تا آن را به صدا تبدیل کنم.", reply_markup=InlineKeyboardMarkup([back_row()]))
            return
        if data.startswith("tts:model:"):
            await on_tts(deps, uid, chat_id, text, data.rsplit(":", 1)[1], deps.settings.voice.voice, context.bot)
        else:
            await on_tts(deps, uid, chat_id, text, "mini", data.rsplit(":", 1)[1], context.bot)
    elif data.startswith("set_voice_name:"):
        filename = data.split(":", 1)[1]
        if deps.settings_store is not None:
            await deps.settings_store.set(uid, tts_voice=filename)
        deps.user_state.setdefault(uid, {})["tts_voice"] = filename
        await _safe_edit(
            query,
            f"✅ صدای پیش‌فرض تو روی {filename} تنظیم شد.",
            reply_markup=InlineKeyboardMarkup([back_row()]),
        )
    elif data == "stop:gen":
        deps.user_state.setdefault(chat_id, {})["stop"] = True
    elif data in ("fb:up", "fb:dn"):
        state = deps.user_state.setdefault(chat_id, {})
        if not state.get("feedback_done"):
            state["feedback_done"] = True
            store = getattr(deps, "feedback", None)
            if store is not None:
                try:
                    await store.record(uid, chat_id, data == "fb:up")
                except Exception as exc:
                    logger.debug("feedback record failed: %s", exc)
        try:
            await query.edit_message_reply_markup(reply_markup=post_feedback_keyboard())
        except Exception as exc:
            logger.debug("feedback markup edit failed: %s", exc)
    elif data == "regen:last":
        last_text = deps.user_state.get(chat_id, {}).get("last_user_text")
        if last_text:
            await h.on_text(deps, chat_id, uid, last_text, context.bot)
    elif data == "link:go":
        await handle_link_summarize(deps, context.bot, chat_id, uid)
    elif data == "model:pick":
        prefs = await _prefs(deps, uid)
        await _safe_edit(
            query,
            "🤖 مدل شخصی تو\n\nمدلی که دوست داری گفتگوها باهاش انجام شوند را انتخاب کن (فقط برای خودت ذخیره می‌شود):",
            reply_markup=model_picker_keyboard(
                h.user_model_options(deps.settings), prefs["model_spec"]
            ),
        )
    elif data.startswith("model:set:"):
        options = h.user_model_options(deps.settings)
        try:
            spec = options[int(data.rsplit(":", 1)[1])][0]
        except (ValueError, IndexError):
            spec = None
        if spec:
            deps.user_state.setdefault(uid, {})["model_spec"] = spec
            if deps.settings_store is not None:
                await deps.settings_store.set(uid, model_spec=spec)
        await _safe_edit(
            query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data == "persona:next":
        prefs = await _prefs(deps, uid)
        tones = [tone for _, tone in h.PERSONA_PRESETS]
        current = prefs.get("persona_tone")
        next_tone = tones[(tones.index(current) + 1) % len(tones)] if current in tones else tones[0]
        deps.user_state.setdefault(uid, {})["persona_tone"] = next_tone
        if deps.settings_store is not None:
            await deps.settings_store.set(uid, persona_tone=next_tone)
        await _safe_edit(
            query,
            await _settings_text(deps, uid),
            reply_markup=await _settings_keyboard(deps, uid),
        )
    elif data.startswith("admin:"):
        action = data.split(":", 1)[1]
        text, markup = await handle_admin_callback(deps, context.bot, uid, chat_id, action)
        await _safe_edit(query, text, reply_markup=markup)
    elif data.startswith("buy:"):
        key = data.split(":", 1)[1]
        try:
            ok = await send_package_invoice(context.bot, chat_id, key)
        except Exception as exc:
            logger.warning("send invoice failed: %s", exc)
            ok = False
        if not ok:
            await _safe_edit(
            query,
            "⚠️ ساخت فاکتور ممکن نشد؛ کمی بعد دوباره تلاش کن.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("⭐ خرید اعتبار", callback_data="nav:economy")],
                    back_row(),
                ]
            ),
        )
    elif data.startswith("pay:"):
        # هر تعامل پرداختی، حالت انتظار کد پیگیری/تخفیف را پاک می‌کند
        deps.user_state.get(uid, {}).pop("awaiting_payment_track", None)
        deps.user_state.get(uid, {}).pop("awaiting_promo_code", None)
        parts = data.split(":", 2)
        action = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else ""
        if action == "admin_list":
            if not is_staff(deps.settings, uid):
                await _safe_edit(
                    query,
                    "⛔ فقط مالک ربات می‌تواند سفارش‌های پرداخت را بررسی کند.",
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
            else:
                can_manage = is_admin(deps.settings, uid)
                text, markup = await on_admin_payments(deps, can_manage=can_manage)
                await _safe_edit(query, text, reply_markup=markup)
        elif action in ("admin_ok", "admin_no"):
            if not is_admin(deps.settings, uid):
                if is_support(deps.settings, uid):
                    denial = "⛔ این عملیات فقط برای مالک ربات است."
                else:
                    denial = "⛔ فقط مالک ربات می‌تواند سفارش‌های پرداخت را بررسی کند."
                await _safe_edit(
                    query,
                    denial,
                    reply_markup=InlineKeyboardMarkup([back_row()]),
                )
            else:
                text, markup = await on_admin_payment_action(
                    deps, arg, uid, action == "admin_ok", context.bot
                )
                await _safe_edit(query, text, reply_markup=markup)
        elif action == "promo":
            text, markup = await on_pay_promo_prompt(deps, uid, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "promo_clear":
            text, markup = await on_pay_promo_clear(deps, uid, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "off":
            await _safe_edit(
                query,
                method_unavailable_message(deps.settings, arg),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("⭐ خرید با Telegram Stars", callback_data="nav:economy")],
                        back_row(),
                    ]
                ),
            )
        elif action == "pick":
            text, markup = await on_payment_pick(deps, arg, uid=uid)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "card":
            text, markup = await on_pay_card(deps, uid, chat_id, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "online":
            text, markup = await on_pay_online(deps, uid, chat_id, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "crypto":
            text, markup = await on_pay_crypto(deps, uid, chat_id, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "check":
            text, markup = await on_pay_check(deps, uid, arg, context.bot)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "cancel":
            text, markup = await on_pay_cancel(deps, uid, arg)
            await _safe_edit(query, text, reply_markup=markup)
        elif action == "track":
            text, markup = await on_pay_track_prompt(deps, uid, arg)
            await _safe_edit(query, text, reply_markup=markup)
    elif data.startswith(("approve:", "deny:")):
        if not is_admin(deps.settings, uid):
            await _safe_edit(query, "⛔ فقط مالک می‌تواند اکشن حساس را تأیید کند.", reply_markup=InlineKeyboardMarkup([back_row()]))
            return
        approvals = context.bot_data.get("approvals")
        if approvals is None:
            await _safe_edit(query, "⚠️ سامانهٔ تأیید آماده نیست؛ ربات را یک‌بار ری‌استارت کن.")
            return
        approved = data.startswith("approve:")
        try:
            approval_id = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            approval_id = None
        ok = (
            await approvals.resolve(approval_id, approved, uid)
            if approval_id is not None
            else False
        )
        logger.info("approval callback id=%s approved=%s by=%s ok=%s", data, approved, uid, ok)
        suffix = "✅ تأیید و اجرا شد" if ok and approved else "❌ رد شد" if ok else "⏱ منقضی یا نامعتبر"
        base_text = "⚠️ درخواست اکشن حساس"
        if getattr(query, "message", None) is not None and getattr(query.message, "text", None):
            base_text = query.message.text
        await _safe_edit(
            query, f"{base_text}\n\n{suffix}", reply_markup=InlineKeyboardMarkup([back_row()])
        )


async def _on_inline_query(update, context):
    await on_inline_query(context.bot_data["deps"], update.inline_query, context.bot)


async def _on_pre_checkout(update, context):
    await answer_pre_checkout(update.pre_checkout_query)


async def _on_successful_payment(update, context):
    deps = context.bot_data["deps"]
    text = await apply_successful_payment(deps, update.effective_user.id, update.message.successful_payment)
    await update.message.reply_text(text, reply_markup=_private_back_markup(update))


async def _on_chosen_inline_result(update, context):
    await on_chosen_inline_result(context.bot_data["deps"], update.chosen_inline_result, context.bot)


async def _on_error(update, context):
    logger.error("handler error", exc_info=context.error)
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text("⚠️ خطای غیرمنتظره رخ داد. لطفاً دوباره تلاش کنید.")
    except Exception:
        logger.debug("failed to notify user about error")


async def initialize_runtime(app: Application) -> None:
    """Explicit post-start init for custom loops (PTB calls post_init only in run_polling)."""
    await _post_init(app)


def build_application(settings: Settings, deps) -> Application:
    app = (
        Application.builder()
        .token(settings.bot.token)
        .concurrent_updates(True)
        .post_init(_post_init)
        .build()
    )
    app.bot_data["settings"] = settings
    app.bot_data["deps"] = deps

    _block_checker = deps.settings_store.is_blocked if getattr(deps, "settings_store", None) is not None else None
    _user_touch = deps.settings_store.touch_user if getattr(deps, "settings_store", None) is not None else None
    app.add_handler(
        TypeHandler(Update, AuthMiddleware(settings, block_checker=_block_checker, user_touch=_user_touch)),
        group=-1,
    )
    app.add_handler(CommandHandler("start", _cmd_start))
    app.add_handler(CommandHandler("new", _cmd_new))
    app.add_handler(CommandHandler("youtube", _cmd_youtube))
    app.add_handler(CommandHandler("yt", _cmd_youtube))
    app.add_handler(CommandHandler("summary", _cmd_summary))
    app.add_handler(CommandHandler("stop", _cmd_stop))
    app.add_handler(CommandHandler("cancel", _cmd_cancel))
    app.add_handler(CommandHandler("memory", _cmd_memory))
    app.add_handler(CommandHandler("reminders", _cmd_reminders))
    app.add_handler(CommandHandler("briefing", _cmd_briefing))
    app.add_handler(CommandHandler("settings", _cmd_settings))
    app.add_handler(CommandHandler("help", _cmd_help))
    app.add_handler(CommandHandler("status", _cmd_status))
    app.add_handler(CommandHandler("audit", _cmd_audit))
    app.add_handler(CommandHandler("admin", _cmd_admin))
    app.add_handler(CommandHandler("model", _cmd_model))
    app.add_handler(CommandHandler("rates", _cmd_rates))
    app.add_handler(CommandHandler("weather", _cmd_weather))
    app.add_handler(CommandHandler("news", _cmd_news))
    app.add_handler(CommandHandler("buy", _cmd_buy))
    app.add_handler(CommandHandler("balance", _cmd_balance))
    app.add_handler(CommandHandler("payments", _cmd_payments))
    app.add_handler(CommandHandler("redeem", _cmd_redeem))
    app.add_handler(CommandHandler("invite", _cmd_invite))
    app.add_handler(CommandHandler("weekly", _cmd_weekly))
    app.add_handler(CommandHandler("groupreport", _cmd_groupreport))
    from functools import partial

    app.add_handler(CommandHandler("rasmi", partial(_cmd_style, style="formal")))
    app.add_handler(CommandHandler("mohavere", partial(_cmd_style, style="colloquial")))
    app.add_handler(CommandHandler("terms", _cmd_terms))
    app.add_handler(CommandHandler("privacy", _cmd_privacy))
    app.add_handler(CommandHandler("alias", _cmd_alias))
    app.add_handler(CommandHandler("support", _cmd_support))
    app.add_handler(CommandHandler("feedback", _cmd_support))
    app.add_handler(CommandHandler("export", _cmd_export))
    app.add_handler(CommandHandler("delete", _cmd_delete))
    app.add_handler(CommandHandler("delete_me", _cmd_delete))
    app.add_handler(CommandHandler("voice", _cmd_voice))
    app.add_handler(CommandHandler("tts", _cmd_tts))
    app.add_handler(CommandHandler("voices", _cmd_voices))
    app.add_handler(CommandHandler("history", _cmd_history))
    app.add_handler(CommandHandler("docs", _cmd_docs))
    app.add_handler(CommandHandler("forgetdoc", _cmd_forgetdoc))
    app.add_handler(CommandHandler("image", _cmd_image))
    app.add_handler(CommandHandler("studio", _cmd_studio))
    app.add_handler(CommandHandler("voicestudio", _cmd_voicestudio))
    app.add_handler(MessageHandler(filters.Document.ALL, _on_document))
    app.add_handler(MessageHandler(filters.PHOTO, _on_photo))
    app.add_handler(InlineQueryHandler(_on_inline_query))
    app.add_handler(ChosenInlineResultHandler(_on_chosen_inline_result))
    app.add_handler(CallbackQueryHandler(_on_callback))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, _on_voice))
    app.add_handler(PreCheckoutQueryHandler(_on_pre_checkout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, _on_successful_payment))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _on_text))
    app.add_error_handler(_on_error)
    return app
