"""Handler logic, decoupled from PTB (Cilla bot.py pattern: pure async + thin adapters)."""
from __future__ import annotations

import logging
from uuid import uuid4

from langchain_core.messages import HumanMessage
from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps, build_graph, thread_id_for
from agenttg.config import ConfigError
from agenttg.streaming import ResponseStreamer
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import (
    chat_nav_keyboard,
    memory_keyboard,
    retry_keyboard,
    start_keyboard,
    stop_keyboard,
)
from agenttg.usage import UsageCallback

logger = logging.getLogger(__name__)

START_TEXT = (
    "👑 سلام! من دستیار هوشمند تو هستم\n"
    "دستیار فارسی‌زبان تلگرام؛ سریع، دقیق و همیشه در دسترس.\n\n"
    "◆ گفتگو و تحقیق با منبع زنده\n"
    "◆ حافظهٔ شخصی، اسناد و یادآور\n"
    "◆ خلاصهٔ یوتیوب، استودیوی صدا و تصویر\n"
    "◆ درک عکس و تحلیل سند\n\n"
    "🎁 ۳ اعتبار رایگان شروع داری (تصویر، صدا و رونویسی؛ هرکدام ۱ اعتبار)\n"
    "شروع کن: یک پیام بنویس، یا از دکمه‌های زیر انتخاب کن."
)
HELP_TEXT = (
    "❓ راهنمای دستیار\n\n"
    "💬 گفتگو و تحقیق\n"
    "متن بنویس؛ برای خبر و قیمت روز می‌گردم و منبع می‌دهم. وسط پاسخ با ⛔ یا /stop متوقف کن. گفتگوی تازه: /new\n\n"
    "🧠 حافظه و اسناد\n"
    "«یادت باشه …» یعنی ذخیره در حافظه؛ مشاهده و حذف با /memory\n"
    "فایل PDF/TXT/DOCX بفرست و از آن بپرس؛ /docs و /forgetdoc <شناسه>\n\n"
    "⏰ یادآور و Briefing\n"
    "با زبان طبیعی یادآور بساز؛ فهرست با /reminders\n"
    "اخبار روزانه ساعت ۹ تهران؛ فوری با /briefing now\n\n"
    "📺 یوتیوب\n"
    "/youtube یا لینک را مستقیم بفرست؛ خلاصهٔ کوتاه، کامل یا با زمان‌بندی\n\n"
    "🎙 صدا و 🎬 تصویر\n"
    "ویس ← متن و متن ← صدا با /voice و /voices (در صورت فعال بودن سرویس صوتی)\n"
    "/image <توصیف> یا /studio؛ عکس بفرستی تحلیلش می‌کنم\n\n"
    "👥 گروه‌ها\n"
    "منشن یا ریپلای کن؛ خلاصهٔ چت با /summary 24h (ادمین گروه یا مالک)\n\n"
    "⭐ اعتبار و خرید\n"
    "موجودی و تراکنش‌ها با /balance؛ خرید آنی با Telegram Stars از /buy\n"
    "دوستانت را با /invite دعوت کن؛ هر دو طرف ۱ اعتبار هدیه می‌گیرید\n\n"
    "⚙️ تنظیمات و دادهٔ من\n"
    "/settings — حالت صوتی، زبان پاسخ و Briefing روزانه\n"
    "/export — خروجی کامل داده‌های تو (فقط در چت خصوصی)\n\n"
    "📩 پشتیبانی: /support <متن پیام>\n"
    "📜 حقوقی: /terms و /privacy"
)
TERMS_TEXT = (
    "📜 شرایط استفاده\n\n"
    "۱) با استفاده از ربات، این شرایط را می‌پذیری؛ اگر موافق نیستی، استفاده نکن.\n"
    "۲) کاربرد مجاز: استفادهٔ قانونی و شخصی از قابلیت‌های ربات (گفتگو، جستجو، اسناد، یادآور، صوت و تصویر). ارسال محتوای غیرقانونی، مخرب یا ناقض حقوق دیگران ممنوع است و ممکن است دسترسی مسدود شود.\n"
    "۳) اعتبار: بعضی قابلیت‌ها (تصویر، صدا، رونویسی) به‌ازای هر اجرا ۱ اعتبار مصرف می‌کنند. خرید با Telegram Stars است و اعتبار پس از پرداخت موفق فوراً اضافه می‌شود؛ اعتبار قابل انتقال به حساب دیگر نیست.\n"
    "۴) دقت پاسخ‌ها: پاسخ‌های هوش مصنوعی ممکن است نادرست یا ناقص باشند؛ برای تصمیم‌های مهم پزشکی، حقوقی و مالی به منابع معتبر مراجعه کن.\n"
    "۵) تغییرات: ممکن است قابلیت‌ها، بسته‌ها یا این شرایط تغییر کند؛ نسخهٔ جاری همین متن است.\n"
    "۶) پشتیبانی و درخواست حذف داده: /support"
)
PRIVACY_TEXT = (
    "🔐 حریم خصوصی\n\n"
    "چه داده‌ای نگه داشته می‌شود؟\n"
    "• مکالمه‌ها و حافظه‌ای که خودت می‌گی (/memory)\n"
    "• اسنادی که آپلود می‌کنی، یادآورها، تنظیماتت و فایل‌های صوتی تولیدشده\n"
    "• فرادادهٔ مصرف (تعداد توکن و هزینهٔ تقریبی مدل) برای داشبورد و کنترل هزینه\n"
    "• در گروه‌ها: پیام‌های ژورنال‌شده برای خلاصه‌سازی (/summary)\n\n"
    "برای چه؟ پردازش درخواست‌های تو، تداوم گفتگو و بهبود سرویس. داده‌ات فروخته نمی‌شود.\n"
    "پردازشگرها: ارائه‌دهندگان مدل هوش مصنوعی و جستجو که برای پاسخ لازم‌اند، و خود تلگرام.\n"
    "کنترل تو: با /export همهٔ داده‌هایت را به‌صورت فایل JSON بگیر (فقط در چت خصوصی) و برای حذف داده از /support پیام بده.\n"
    "نگهداری: تا وقتی داده را حذف نکنی؛ درخواست حذف را با /support ثبت کن."
)


async def on_memory_text(deps: Deps, user_id: int, text: str) -> str | None:
    """اگر کاربر در حالت افزودن حافظه است، این پیام را fact ذخیره کن؛ وگرنه None."""
    state = deps.user_state.get(user_id, {})
    if not state.get("awaiting_memory"):
        return None
    text = text.strip()
    state.pop("awaiting_memory", None)
    if not text:
        return "متن خالی است. یک واقعیت بنویس تا ذخیره کنم."
    await deps.memory.remember(user_id, text, "عمومی")
    return f"✅ در حافظه ذخیره شد: {text}"


def current_thread(deps: Deps, chat_id: int) -> str:
    suffix = deps.user_state.get(chat_id, {}).get("thread_suffix")
    base = thread_id_for(chat_id)
    return f"{base}-{suffix}" if suffix else base


def voice_mode_of(deps: Deps, user_id: int) -> str:
    return deps.user_state.get(user_id, {}).get("voice_mode", deps.settings.voice.mode)


async def on_text(
    deps: Deps, chat_id: int, user_id: int, text: str, bot, stream_text: bool = True,
    content=None,
) -> str | None:
    stored: dict = {}
    if deps.settings_store is not None:
        stored = await deps.settings_store.get(user_id)
        if stored:
            state = deps.user_state.setdefault(user_id, {})
            for key, value in stored.items():
                state.setdefault(key, value)
    lock = deps.lock_for(chat_id)
    if lock.locked():
        await bot.send_message(chat_id, "⏳ پاسخ پیام قبلی در حال آماده شدن است. لطفاً چند لحظه صبر کن.")
        return None
    if not is_admin(deps.settings, user_id):
        allowed, retry_after = deps.rate_limiter.check(user_id)
        if not allowed:
            await bot.send_message(chat_id, f"⏳ کمی آرام‌تر! لطفاً {retry_after} ثانیه بعد دوباره بفرست.")
            return None
    async with lock:
        state = deps.user_state.setdefault(chat_id, {})
        state["stop"] = False
        state["last_user_text"] = text
        state["feedback_done"] = False
        streamer = ResponseStreamer(
            bot, chat_id,
            use_draft=bool(
                stream_text
                and getattr(deps.settings.bot, "stream_draft", False)
                and chat_id > 0
            ),
        )
        if stream_text:
            await streamer.start(reply_markup=stop_keyboard())
        config = {"configurable": {"thread_id": current_thread(deps, chat_id)}}
        if deps.usage_store is not None:
            config["callbacks"] = [
                UsageCallback(
                    deps.usage_store, user_id,
                    getattr(deps.settings.models, "pricing", None) or None,
                )
            ]
        context = {
            "user_id": user_id, "chat_id": chat_id, "reminder_store": deps.reminders,
            "doc_store": deps.docs, "bot": bot, "credits": deps.credits,
            "language": stored.get("language") or "fa",
            "persona_name": stored.get("persona_name") or deps.settings.persona.name,
            "persona_tone": stored.get("persona_tone") or deps.settings.persona.tone,
        }
        payload = (
            {"messages": [HumanMessage(content=content)]}
            if content is not None
            else {"messages": [("user", text)]}
        )
        active_graph = deps.vision_graph if (content is not None and deps.vision_graph is not None) else deps.graph
        final_text = ""
        in_tool_phase = False
        try:
            async for token, meta in active_graph.astream(
                payload, config=config, context=context, stream_mode="messages"
            ):
                if state.get("stop"):
                    nav_markup = chat_nav_keyboard() if chat_id > 0 else None
                    await streamer.cancel(reply_markup=nav_markup)
                    return None
                node = meta.get("langgraph_node")
                if node == "tools":
                    in_tool_phase = True
                    if stream_text:
                        await streamer.update("🔍 در حال استفاده از ابزارها…", force=True)
                    continue
                if node != "model":
                    continue  # خروجی middlewareها (مثل خلاصه‌سازی) به کاربر نمی‌رسد
                if in_tool_phase:
                    final_text = ""  # فقط نوبت پاسخ نهایی مدل؛ متن قبل از tool-call حذف می‌شود
                    in_tool_phase = False
                content = getattr(token, "content", "")
                if isinstance(content, list):
                    content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                if content:
                    final_text += content
                    if stream_text:
                        await streamer.update(final_text)
            if not final_text:
                graph_state = await active_graph.aget_state(config)
                final_text = graph_state.values["messages"][-1].content
            if stream_text:
                nav_markup = chat_nav_keyboard() if chat_id > 0 else None
                await streamer.finish(final_text, reply_markup=nav_markup)
            state.pop("last_failed_text", None)
            return final_text
        except Exception:
            logger.exception("agent invocation failed for chat %s", chat_id)
            state["last_failed_text"] = text
            await bot.send_message(
                chat_id,
                "⚠️ سرویس موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره امتحان کنید.",
                reply_markup=retry_keyboard(),
            )
            return None
        finally:
            state.pop("stop", None)


async def on_new(deps: Deps, chat_id: int) -> str:
    deps.user_state.setdefault(chat_id, {})["thread_suffix"] = uuid4().hex[:8]
    return "🆕 گفتگوی جدید شروع شد. چطور کمکت کنم؟"


async def on_memory_view(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    facts = await deps.memory.list_facts(user_id)
    if not facts:
        return "🧠 حافظه هنوز خالی است. در گفتگو بگو چیزهایی که دوست داری به‌خاطر بسپارم.", memory_keyboard([])
    shown = facts[:20]
    lines = "\n".join(f"• [{f.category}] {f.text[:120]}" for f in shown)
    if len(facts) > 20:
        lines += f"\n… و {_fa_num(len(facts) - 20)} مورد دیگر"
    return f"🧠 حافظهٔ من دربارهٔ تو:\n{lines}", memory_keyboard(shown)


def _fa_num(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


async def on_forget(deps: Deps, key: str, user_id: int) -> str:
    removed = await deps.memory.forget_by_id(user_id, key)
    return "🗑 حذف شد." if removed else "چیزی با این مشخصات در حافظه نبود."


async def on_settings_toggle(deps: Deps, mode: str, user_id: int) -> bool:
    if mode not in ("off", "on", "auto"):
        return False
    deps.user_state.setdefault(user_id, {})["voice_mode"] = mode
    if deps.settings_store is not None:
        await deps.settings_store.set(user_id, voice_mode=mode)
    return True


async def on_model_set(deps: Deps, model_spec: str, user_id: int) -> str:
    if not is_admin(deps.settings, user_id):
        return "⛔ فقط مالک می‌تواند مدل را عوض کند."
    try:
        async with deps.model_lock:
            previous_main = deps.settings.models.main
            deps.settings.models.main = model_spec
            try:
                deps.graph = await build_graph(deps.settings, deps.checkpointer, deps.store)
                vision_spec = deps.settings.models.vision_model
                if vision_spec and vision_spec != model_spec:
                    from agenttg.models_registry import build_model_for_spec

                    deps.vision_graph = await build_graph(
                        deps.settings, deps.checkpointer, deps.store,
                        model=build_model_for_spec(deps.settings, vision_spec),
                    )
                else:
                    deps.vision_graph = None
            except ConfigError:
                deps.settings.models.main = previous_main
                raise
    except ConfigError:
        return "فرمت مدل نامعتبر است. نمونهٔ درست: 1xai:gpt-4o-mini"
    return f"🤖 مدل به «{model_spec}» تغییر کرد (تا ری‌استارت بعدی)."


# لحن‌های آمادهٔ دستیار (پرسونا)؛ مقدار tone مستقیم در system prompt کاربر استفاده می‌شود.
PERSONA_PRESETS: list[tuple[str, str]] = [
    ("رسمی و حرفه‌ای", "رسمی، دقیق و حرفه‌ای"),
    ("صمیمی", "صمیمی و دوستانه"),
    ("کوتاه و مستقیم", "کوتاه، مستقیم و بدون حاشیه"),
    ("طنز ملایم", "خوش‌ذوق با طنز ملایم و محترمانه"),
]


def persona_preset_label(tone: str | None) -> str:
    if not tone:
        return "پیش‌فرض"
    for label, value in PERSONA_PRESETS:
        if tone == value:
            return label
    return "شخصی‌سازی‌شده"


def settings_text(
    voice_mode: str | None = None,
    language: str | None = None,
    briefing_enabled: bool | None = None,
    persona_tone: str | None = None,
) -> str:
    if voice_mode is None and language is None and briefing_enabled is None and persona_tone is None:
        return "⚙️ تنظیمات · خانه › تنظیمات\nمقدارها را با دکمه تغییر بده؛ ذخیره‌سازی فوری است."
    lines = ["⚙️ تنظیمات · خانه › تنظیمات", ""]
    if voice_mode is not None:
        lines.append(f"🎙 پاسخ صوتی: {voice_mode}")
    if language is not None:
        lines.append(f"🌐 زبان پاسخ: {'فارسی' if str(language).lower().startswith('fa') else 'English'}")
    if briefing_enabled is not None:
        lines.append(f"🌅 Briefing روزانه: {'روشن ✓' if briefing_enabled else 'خاموش'}")
    if persona_tone is not None:
        lines.append(f"🎭 لحن دستیار: {persona_preset_label(persona_tone)}")
    lines.append("\nمقدارها را با دکمه تغییر بده؛ ذخیره‌سازی فوری است.")
    return "\n".join(lines)


async def on_status(deps: Deps) -> str:
    return (
        "🟢 ربات فعال است\n"
        f"مدل اصلی: {deps.settings.models.main}\n"
        f"مدل کمکی: {deps.settings.models.utility}\n"
        f"حالت صوتی پیش‌فرض: {deps.settings.voice.mode}\n"
        f"پنل وب: {'فعال' if deps.settings.webapp.enabled else 'غیرفعال'}\n"
        f"سرویس صوتی: {deps.settings.voice.cilla_base_url}"
    )


__all__ = [
    "START_TEXT",
    "HELP_TEXT",
    "TERMS_TEXT",
    "PRIVACY_TEXT",
    "current_thread",
    "voice_mode_of",
    "on_text",
    "on_new",
    "on_memory_view",
    "on_forget",
    "on_settings_toggle",
    "on_model_set",
    "settings_text",
    "on_status",
    "start_keyboard",
]
