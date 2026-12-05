"""PTB Application wiring: handlers, callbacks, errors, scoped commands."""
from __future__ import annotations

import logging

from telegram import BotCommand, BotCommandScopeChat, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChosenInlineResultHandler,
    CommandHandler,
    InlineQueryHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from agenttg.briefing import send_briefing
from agenttg.config import Settings
from agenttg.telegram import handlers as h
from agenttg.telegram.auth import AuthMiddleware, is_admin
from agenttg.telegram.document_handlers import on_docs, on_document, on_forgetdoc
from agenttg.telegram.history_handlers import on_history
from agenttg.telegram.image_handlers import (
    DEFAULT_STUDIO,
    istudio_keyboard,
    istudio_text,
    on_image,
    on_image_edit,
    on_image_edit_request,
    on_istudio_generate,
    on_istudio_set,
    on_pending_image,
    on_studio,
    on_studio_generate,
    on_studio_set,
    studio_keyboard,
    studio_text,
)
from agenttg.telegram.inline_handlers import on_chosen_inline_result, on_inline_query
from agenttg.telegram.keyboards import back_row, settings_keyboard, start_keyboard, voice_choice_keyboard
from agenttg.telegram.reminder_handlers import on_cancel_reminder, on_reminders
from agenttg.telegram.tts_handlers import VOICES, on_pending_tts, on_tts, tts_model_keyboard
from agenttg.telegram.voice_studio_handlers import (
    on_voice_studio,
    on_voice_studio_generate,
    on_voice_studio_set,
    on_voice_studio_stt,
    voice_studio_keyboard,
    voice_studio_text,
)
from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.journal import MessageJournal
from agenttg.telegram_actions.server import actions_db_path

logger = logging.getLogger(__name__)

BASE_COMMANDS = [
    ("start", "شروع و معرفی"),
    ("new", "گفتگوی جدید"),
    ("memory", "حافظهٔ من"),
    ("voice", "حالت پاسخ صوتی"),
    ("help", "راهنما"),
]
ADMIN_EXTRA = [("model", "تغییر مدل"), ("status", "وضعیت سرویس"), ("audit", "گزارش اکشن‌ها")]


def commands_for(is_admin: bool) -> list[tuple[str, str]]:
    return BASE_COMMANDS + (ADMIN_EXTRA if is_admin else [])


def _start_kb(deps) -> InlineKeyboardMarkup:
    return start_keyboard(deps.settings.webapp.public_url if deps.settings.webapp.enabled else None)


async def _post_init(app: Application) -> None:
    settings = app.bot_data["settings"]
    journal = MessageJournal(actions_db_path(settings))
    await journal.setup()
    app.bot_data["journal"] = journal
    approvals = ApprovalManager(actions_db_path(settings))
    await approvals.setup()
    app.bot_data["approvals"] = approvals
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in commands_for(False)])
    for admin_id in settings.bot.admin_ids:
        await app.bot.set_my_commands(
            [BotCommand(c, d) for c, d in commands_for(True)],
            scope=BotCommandScopeChat(chat_id=admin_id),
        )
    if settings.webapp.enabled:
        from telegram import MenuButtonWebApp, WebAppInfo

        await app.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="🎛 پنل", web_app=WebAppInfo(url=settings.webapp.public_url))
        )


async def _cmd_start(update, context):
    deps = context.bot_data["deps"]
    await update.message.reply_text(h.START_TEXT, reply_markup=_start_kb(deps))


async def _cmd_new(update, context):
    deps = context.bot_data["deps"]
    text = await h.on_new(deps, update.effective_chat.id)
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
        await send_briefing(deps, update.effective_user.id, context.bot)
    else:
        await update.message.reply_text("برای دریافت Briefing فوری: /briefing now — روزانه ساعت ۹:۰۰ تهران ارسال می‌شود.")


async def _cmd_tts(update, context):
    deps = context.bot_data["deps"]
    text = " ".join(context.args or []).strip()
    if not text:
        await update.message.reply_text("برای تبدیل متن فارسی به گفتار: /tts سلام، این یک آزمایش است")
        return
    deps.user_state.setdefault(update.effective_user.id, {})["tts_text"] = text
    await update.message.reply_text("مدل یا صدای گوینده را انتخاب کن:", reply_markup=tts_model_keyboard())


async def _cmd_voices(update, context):
    buttons = [
        [InlineKeyboardButton(f"🎙 {label}", callback_data=f"set_voice_name:{filename}")]
        for filename, label in VOICES
    ]
    await update.message.reply_text("صدای پیش‌فرض را انتخاب کن:", reply_markup=InlineKeyboardMarkup(buttons))


async def _cmd_history(update, context):
    await on_history(context.bot_data["deps"], update.effective_chat.id, context.bot)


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
    text, _ = await on_docs(deps, update.effective_user.id)
    await update.message.reply_text(text)


async def _cmd_forgetdoc(update, context):
    deps = context.bot_data["deps"]
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("استفاده: /forgetdoc <شناسهٔ سند>")
        return
    ok = await on_forgetdoc(deps, int(context.args[0]), update.effective_user.id)
    await update.message.reply_text("🗑 سند حذف شد." if ok else "سند پیدا نشد.")


async def _on_photo(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    state = deps.user_state.get(uid, {})
    if not state.get("awaiting_image_edit"):
        await update.message.reply_text("🖼 از دکمهٔ «ویرایش عکس من» در 🎬 استودیو تصویر استفاده کن.")
        return
    from pathlib import Path
    from uuid import uuid4

    path = Path("data/tmp") / f"{uuid4().hex}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    photo = update.message.photo[-1]
    tg_file = await photo.get_file()
    await tg_file.download_to_drive(path)
    state.pop("awaiting_image_edit", None)
    try:
        await on_image_edit(deps, uid, update.effective_chat.id, path.read_bytes(), update.message.caption or "", context.bot)
    finally:
        path.unlink(missing_ok=True)


async def _on_document(update, context):
    from pathlib import Path
    from uuid import uuid4

    deps = context.bot_data["deps"]
    doc = update.message.document
    tg_file = await doc.get_file()
    path = Path("data/tmp") / f"{uuid4().hex}_{doc.file_name}"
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
        h.settings_text(),
        reply_markup=settings_keyboard(h.voice_mode_of(deps, uid), is_admin(deps.settings, uid)),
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


async def _cmd_voice(update, context):
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    if not context.args:
        mode = h.voice_mode_of(deps, uid)
        await update.message.reply_text(
            f"🎙 حالت فعلی: {mode}\nبرای تغییر: /voice off (فقط متن) · /voice auto (ویس↔صدا) · /voice on (همیشه صوتی)"
        )
        return
    ok = await h.on_settings_toggle(deps, context.args[0], uid)
    if ok:
        await update.message.reply_text(f"🎙 حالت پاسخ صوتی روی «{context.args[0]}» تنظیم شد.")
    else:
        await update.message.reply_text("حالت نامعتبر — یکی از off / on / auto را بفرست.")


async def _on_voice(update, context):
    from pathlib import Path
    from uuid import uuid4

    from agenttg.telegram.voice_handlers import on_voice

    deps = context.bot_data["deps"]
    media = update.message.voice or update.message.audio
    tg_file = await media.get_file()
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
    if not context.args:
        await update.message.reply_text("فرمت: /model provider:model — مثلاً /model openai:gpt-4o-mini")
        return
    await update.message.reply_text(await h.on_model_set(deps, context.args[0], uid))


async def _on_text(update, context):
    deps = context.bot_data["deps"]
    message = update.message
    text = message.text or ""
    uid = update.effective_user.id
    if deps.user_state.get(uid, {}).get("awaiting_tts"):
        deps.user_state[uid]["tts_text"] = text
        await on_pending_tts(deps, uid, context.bot, update.effective_chat.id)
        return
    if deps.user_state.get(uid, {}).get("awaiting_image"):
        deps.user_state[uid]["image_prompt"] = text
        await on_pending_image(deps, uid, context.bot, update.effective_chat.id)
        return
    pending = await h.on_memory_text(deps, uid, text)
    if pending is not None:
        await message.reply_text(pending)
        return
    if update.effective_chat.type != "private":
        journal = context.bot_data.get("journal")
        if journal is not None:
            await journal.record(
                update.effective_chat.id, message.message_id, update.effective_user.full_name or "", text
            )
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


async def _safe_edit(query, text: str, reply_markup=None) -> None:
    """ویرایش امن منوها؛ ویرایش بدون تغییر در تلگرام خطا نیست، no-op است."""
    try:
        await query.edit_message_text(text, reply_markup=reply_markup)
    except BadRequest as exc:
        if "Message is not modified" not in str(exc):
            raise


async def _on_callback(update, context):
    query = update.callback_query
    await query.answer()
    deps = context.bot_data["deps"]
    uid = update.effective_user.id
    chat_id = update.effective_chat.id if update.effective_chat is not None else update.effective_user.id
    data = query.data or ""

    if data == "nav:start" or data == "noop:chat":
        await _safe_edit(query, h.START_TEXT, reply_markup=_start_kb(deps))
    elif data == "nav:chat":
        await _safe_edit(
            query,
            "💬 فقط پیامت را بفرست — همین‌جا مستقیم به هوش مصنوعی می‌رسد.\n"
            "مثلاً: «آخرین خبرهای AI رو با منبع بگو» یا «یادت باشه قهوه دوست دارم».\n"
            "برای شروع صوتی، یک ویس کوتاه بفرست.",
            reply_markup=InlineKeyboardMarkup([back_row()]),
        )
    elif data == "nav:research":
        await _safe_edit(
            query,
            "🔍 برای تحقیق، فقط موضوع را بفرست. مثال‌ها:\n"
            "• آخرین خبرهای AI رو با منبع بگو\n"
            "• تفاوت LangGraph و PydanticAI رو مقایسه کن\n"
            "• این لینک رو خلاصه کن: https://example.com",
            reply_markup=InlineKeyboardMarkup([back_row()]),
        )
    elif data == "nav:reminders":
        text, markup = await on_reminders(deps, uid, context.bot)
        await _safe_edit(query, text, reply_markup=markup)
    elif data == "nav:briefing":
        await send_briefing(deps, uid, context.bot)
    elif data == "nav:docs":
        text, _ = await on_docs(deps, uid)
        await _safe_edit(query, text, reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data == "vstudio:open":
        await on_voice_studio(deps, uid, chat_id, context.bot)
    elif data.startswith("vstudio:"):
        key = data.split(":", 1)[1]
        if key == "history":
            await on_history(deps, chat_id, context.bot)
        else:
            if key == "stt":
                await on_voice_studio_stt(deps, uid, context.bot)
                await _safe_edit(query, "🎙 ویس کوتاه بفرست تا متن آن را نشان دهم.", reply_markup=voice_studio_keyboard(deps.user_state[uid]))
            elif key == "tts":
                await on_voice_studio_generate(deps, uid, context.bot)
                await _safe_edit(query, "🗣 متن فارسی را بفرست تا به صدا تبدیل کنم.", reply_markup=voice_studio_keyboard(deps.user_state[uid]))
            else:
                await on_voice_studio_set(deps, uid, key, context.bot)
                await _safe_edit(query, voice_studio_text(deps.user_state[uid]), reply_markup=voice_studio_keyboard(deps.user_state[uid]))
    elif data.startswith("istudio:"):
        key = data.split(":", 1)[1]
        if key == "generate":
            await on_istudio_generate(deps, uid, context.bot)
            await _safe_edit(query, "🎬 فقط توصیف تصویر را بفرست تا بسازم.", reply_markup=InlineKeyboardMarkup([back_row()]))
        elif key == "edit":
            await on_image_edit_request(deps, uid, context.bot)
            await _safe_edit(query, "🖼 عکست را بفرست و در caption بگو چطور ویرایش کنم.", reply_markup=InlineKeyboardMarkup([back_row()]))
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
    elif data == "nav:settings":
        await _safe_edit(query, 
            h.settings_text(),
            reply_markup=settings_keyboard(h.voice_mode_of(deps, uid), is_admin(deps.settings, uid)),
        )
    elif data == "nav:memory":
        text, markup = await h.on_memory_view(deps, uid)
        await _safe_edit(query, text, reply_markup=markup)
    elif data == "nav:help":
        await _safe_edit(query, h.HELP_TEXT, reply_markup=_start_kb(deps))
    elif data == "nav:model":
        await _safe_edit(query, "برای تغییر مدل بفرست: /model provider:model", reply_markup=InlineKeyboardMarkup([back_row()]))
    elif data.startswith("set_voice:"):
        mode = data.split(":", 1)[1]
        await h.on_settings_toggle(deps, mode, uid)
        await _safe_edit(query, 
            h.settings_text(),
            reply_markup=settings_keyboard(h.voice_mode_of(deps, uid), is_admin(deps.settings, uid)),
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
        reminder_id = int(data.split(":", 1)[1])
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
        deps.settings.voice.voice = filename
        await query.edit_message_text(f"✅ صدای پیش‌فرض روی {filename} تنظیم شد.")
    elif data == "stop:gen":
        deps.user_state.setdefault(chat_id, {})["stop"] = True
    elif data.startswith(("approve:", "deny:")):
        if not is_admin(deps.settings, uid):
            await _safe_edit(query, "⛔ فقط مالک می‌تواند اکشن حساس را تأیید کند.", reply_markup=InlineKeyboardMarkup([back_row()]))
            return
        approvals = context.bot_data["approvals"]
        approved = data.startswith("approve:")
        ok = await approvals.resolve(int(data.split(":", 1)[1]), approved, uid)
        suffix = "✅ تأیید و اجرا شد" if ok and approved else "❌ رد شد" if ok else "⏱ منقضی یا نامعتبر"
        await _safe_edit(query, f"{query.message.text}\n\n{suffix}")


async def _on_inline_query(update, context):
    await on_inline_query(context.bot_data["deps"], update.inline_query, context.bot)


async def _on_chosen_inline_result(update, context):
    await on_chosen_inline_result(context.bot_data["deps"], update.chosen_inline_result, context.bot)


async def _on_error(update, context):
    logger.error("handler error", exc_info=context.error)
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text("⚠️ خطای غیرمنتظره رخ داد. لطفاً دوباره تلاش کنید.")
    except Exception:
        logger.debug("failed to notify user about error")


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

    app.add_handler(TypeHandler(Update, AuthMiddleware(settings)), group=-1)
    app.add_handler(CommandHandler("start", _cmd_start))
    app.add_handler(CommandHandler("new", _cmd_new))
    app.add_handler(CommandHandler("memory", _cmd_memory))
    app.add_handler(CommandHandler("reminders", _cmd_reminders))
    app.add_handler(CommandHandler("briefing", _cmd_briefing))
    app.add_handler(CommandHandler("settings", _cmd_settings))
    app.add_handler(CommandHandler("help", _cmd_help))
    app.add_handler(CommandHandler("status", _cmd_status))
    app.add_handler(CommandHandler("audit", _cmd_audit))
    app.add_handler(CommandHandler("model", _cmd_model))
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
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _on_text))
    app.add_error_handler(_on_error)
    return app
