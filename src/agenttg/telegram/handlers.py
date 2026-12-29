"""Handler logic, decoupled from PTB (Cilla bot.py pattern: pure async + thin adapters)."""
from __future__ import annotations

import logging
import time
from uuid import uuid4

from langchain_core.messages import HumanMessage
from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps, build_graph, thread_id_for
from agenttg.config import ConfigError
from agenttg.streaming import ResponseStreamer
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import (
    back_markup_for,
    chat_nav_keyboard,
    memory_keyboard,
    retry_keyboard,
    start_keyboard,
    stop_keyboard,
)
from agenttg.usage import UsageCallback

logger = logging.getLogger(__name__)

START_TEXT = (
    "👑 دستیار هوشمند فارسی‌زبان تو در تلگرام\n"
    "از گفتگو و تحقیق زنده تا حافظه، سند، صوت و تصویر — همه در یک ربات.\n\n"
    "◆ گفتگو و تحقیق با منبع زنده\n"
    "◆ حافظهٔ شخصی، اسناد و یادآور\n"
    "◆ خلاصهٔ یوتیوب، استودیوی صدا و تصویر\n"
    "◆ درک عکس و تحلیل سند\n\n"
    "🎁 ۳ اعتبار رایگان شروع داری (تصویر، صدا و رونویسی؛ هرکدام ۱ اعتبار)\n"
    "🛒 برای ادامه: /buy · 🎟 کد هدیه یا تخفیف داری؟ /redeem <کد>\n"
    "💡 مثال: «قیمت دلار امروز» یا «یه تصویر از غروب دریا بساز»\n"
    "شروع کن: یک پیام بنویس، یا از دکمه‌های زیر انتخاب کن."
)
HELP_TEXT = (
    "❓ راهنمای دستیار\n\n"
    "💬 گفتگو و تحقیق\n"
    "متن بنویس؛ برای خبر و قیمت روز می‌گردم و منبع می‌دهم. وسط پاسخ با ⛔ یا /stop متوقف کن. گفتگوی تازه: /new · لغو هر عملیات در انتظار: /cancel\n"
    "📊 نرخ زنده: /rates (دلار، یورو و طلا) · /weather [شهر] · /news [ai|tech|world]\n"
    "🎭 تبدیل لحن: روی هر پیامی ریپلای کن و /rasmi (رسمی) یا /mohavere (محاوره‌ای) بزن\n\n"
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
    "منشن یا ریپلای کن؛ خلاصهٔ چت با /summary 24h (ادمین گروه یا مالک)\n"
    "گزارش ۷ روز گروه با /groupreport (فعال‌ترین‌ها و رسانه‌ها)\n\n"
    "⭐ اعتبار و خرید\n"
    "موجودی و تراکنش‌ها با /balance؛ خرید با Telegram Stars، کارت‌به‌کارت (تأیید خودکار)، درگاه آنلاین یا USDT-TRC20 از /buy\n"
    "🎟 کد هدیه یا تخفیف داری؟ با /redeem <کد> واردش کن؛ کد تخفیف را هنگام خرید تومانی/رمزارز از دکمهٔ «🏷 کد تخفیف» اعمال کن.\n"
    "دوستانت را با /invite دعوت کن؛ هر دو طرف ۱ اعتبار هدیه می‌گیرید\n\n"
    "⚙️ تنظیمات و دادهٔ من\n"
    "/settings — حالت صوتی، زبان پاسخ و Briefing روزانه\n"
    "/model — انتخاب مدل شخصی با دکمه (برای مالک: تغییر مدل سراسری هم با همین دستور، با ذکر مدل)\n"
    "/export — خروجی کامل داده‌های تو (فقط در چت خصوصی)\n"
    "/delete — حذف کامل حساب و داده‌هایت (فقط در چت خصوصی)\n\n"
    "📩 پشتیبانی: /support <متن پیام> یا /support بدون متن برای ثبت تیکت و ارسال پیام؛ پاسخ تیم در همین چت می‌آید و می‌توانی روی همان پیام ریپلای کنی.\n"
    "📜 حقوقی: /terms و /privacy"
)
TERMS_TEXT = (
    "📜 شرایط استفاده\n\n"
    "۱) با استفاده از ربات، این شرایط را می‌پذیری؛ اگر موافق نیستی، استفاده نکن.\n"
    "۲) کاربرد مجاز: استفادهٔ قانونی و شخصی از قابلیت‌های ربات (گفتگو، جستجو، اسناد، یادآور، صوت و تصویر). ارسال محتوای غیرقانونی، مخرب یا ناقض حقوق دیگران ممنوع است و ممکن است دسترسی مسدود شود.\n"
    "۳) اعتبار و پرداخت: بعضی قابلیت‌ها (تصویر، صدا، رونویسی) به‌ازای هر اجرا ۱ اعتبار مصرف می‌کنند. خرید اعتبار با Telegram Stars یا روش‌های جایگزین (کارت‌به‌کارت، درگاه آنلاین یا USDT-TRC20) ممکن است و اعتبار پس از پرداخت موفق اضافه می‌شود؛ اعتبار قابل انتقال به حساب دیگر نیست. در کارت‌به‌کارت باید دقیقاً مبلغ اعلام‌شده واریز شود؛ در پرداخت رمزارز فقط شبکهٔ اعلام‌شده (USDT-TRC20) معتبر است و ارسال با شبکه یا مبلغ اشتباه مسئولیت کاربر است. در صورت خطای پرداخت با /support پیگیری کن.\n"
    "۴) کدهای هدیه و تخفیف: هر کد فقط طبق شرایط اعلام‌شده (سقف استفاده، انقضا و یک‌بارمصرف بودن کد هدیه) معتبر است. کد تخفیف در زمان ساخت سفارش رزرو و پس از پرداخت موفق مصرف می‌شود و روی Telegram Stars اعمال نمی‌شود. سوءاستفاده، فروش یا استفادهٔ تکراری از کدها مجاز نیست و ممکن است به مسدودشدن دسترسی و لغو اعتبار منجر شود.\n"
    "۵) دقت پاسخ‌ها: پاسخ‌های هوش مصنوعی ممکن است نادرست یا ناقص باشند؛ برای تصمیم‌های مهم پزشکی، حقوقی و مالی به منابع معتبر مراجعه کن.\n"
    "۶) تغییرات: ممکن است قابلیت‌ها، بسته‌ها یا این شرایط تغییر کند؛ نسخهٔ جاری همین متن است.\n"
    "۷) پشتیبانی و نگهداری داده: پیام‌های /support به‌صورت تیکت برای پاسخ‌گویی نگهداری می‌شوند. با حذف حساب، تیکت‌ها هم پاک می‌شوند؛ سوابق مالی و مصرف کدها برای حسابداری و جلوگیری از سوءاستفاده باقی می‌ماند.\n"
    "۸) پشتیبانی: /support · حذف حساب و داده: /delete (خودکار) یا /support"
)
PRIVACY_TEXT = (
    "🔐 حریم خصوصی\n\n"
    "چه داده‌ای نگه داشته می‌شود؟\n"
    "• مکالمه‌ها و حافظه‌ای که خودت می‌گی (/memory)\n"
    "• اسنادی که آپلود می‌کنی، یادآورها، تنظیماتت و فایل‌های صوتی و تصویری تولیدشده\n"
    "• تیکت‌های پشتیبانی و پیام‌هایی که با /support یا دکمهٔ پشتیبانی می‌فرستی\n"
    "• کدهای هدیه/تخفیف استفاده‌شده و وضعیت مصرف آن‌ها\n"
    "• فرادادهٔ مصرف (تعداد توکن و هزینهٔ تقریبی مدل) برای داشبورد و کنترل هزینه\n"
    "• در گروه‌ها: پیام‌های ژورنال‌شده برای خلاصه‌سازی (/summary)\n\n"
    "برای چه؟ پردازش درخواست‌های تو، پاسخ‌گویی پشتیبانی، تداوم گفتگو و بهبود سرویس. داده‌ات فروخته نمی‌شود.\n"
    "پردازشگرها: ارائه‌دهندگان مدل هوش مصنوعی و جستجو که برای پاسخ لازم‌اند، و خود تلگرام.\n"
    "کنترل تو: با /export همهٔ داده‌هایت را به‌صورت فایل JSON بگیر (فقط در چت خصوصی)؛ خروجی شامل تیکت‌های پشتیبانی هم هست. "
    "برای حذف کامل و فوری حساب و داده‌هایت /delete را بزن؛ حذف شامل گفتگوها، حافظه، اسناد، یادآورها، تصاویر، صداها، تیکت‌های پشتیبانی و تنظیمات است و قابل بازگشت نیست. "
    "برای پیگیری دستی هم /support در دسترس است.\n"
    "نگهداری: تا وقتی خودت حذف کنی؛ گردش مالی اعتبار، سفارش‌های پرداخت و رکورد مصرف کدهای هدیه/تخفیف برای حسابداری و جلوگیری از سوءاستفاده نگه داشته می‌شود."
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


_MODEL_LABELS = (
    ("gpt-4o-mini", "سریع و متعادل ⚡"),
    ("qwen3.7-flash", "اقتصادی و سریع 💎"),
    ("gpt-6-luna", "قدرتمندتر 🔥"),
    ("deepseek", "سریع (DeepSeek)"),
    ("claude", "دقیق (Claude)"),
    ("gemini", "چندرسانه‌ای (Gemini)"),
)


def model_label(spec: str) -> str:
    low = (spec or "").lower()
    for key, label in _MODEL_LABELS:
        if key in low:
            return label
    return spec


def user_model_options(settings) -> list[tuple[str, str]]:
    """مدل‌های قابل انتخاب کاربر: مدل اصلی + زنجیرهٔ fallback تنظیمات سرور (بدون تکرار)."""
    specs: list[str] = []
    for spec in [settings.models.main, *settings.models.fallbacks]:
        if spec and spec not in specs:
            specs.append(spec)
    return [(spec, model_label(spec)) for spec in specs]


async def _graph_for_spec(deps: Deps, spec: str):
    """گراف آماده برای یک مدل مشخص با کش روی Deps؛ در خطا گراف اصلی برمی‌گردد."""
    from agenttg.models_registry import build_model_for_spec

    cache = getattr(deps, "model_graphs", None)
    if cache is None:
        try:
            deps.model_graphs = cache = {}
        except Exception:
            return deps.graph
    if spec in cache:
        return cache[spec]
    lock = getattr(deps, "model_cache_lock", None) or deps.model_lock
    async with lock:
        if spec in cache:
            return cache[spec]
        try:
            graph = await build_graph(
                deps.settings,
                deps.checkpointer,
                deps.store,
                model=build_model_for_spec(deps.settings, spec),
            )
        except Exception as exc:
            logger.warning("model %s unavailable, falling back to main: %s", spec, exc)
            return deps.graph
        cache[spec] = graph
        return graph


async def on_text(
    deps: Deps, chat_id: int, user_id: int, text: str, bot, stream_text: bool = True,
    content=None, force_spec: str | None = None,
) -> str | None:
    stored: dict = {}
    if deps.settings_store is not None:
        try:
            stored = await deps.settings_store.get(user_id)
        except Exception as exc:
            logger.warning("settings load failed for %s: %s", user_id, exc)
            stored = {}
        if stored:
            user_state = deps.user_state.setdefault(user_id, {})
            for key, value in stored.items():
                user_state.setdefault(key, value)
    lock = deps.lock_for(chat_id)
    state = deps.user_state.setdefault(chat_id, {})
    if state.get("busy") or lock.locked():
        await bot.send_message(
            chat_id,
            "⏳ پاسخ پیام قبلی در حال آماده شدن است. لطفاً چند لحظه صبر کن.",
            reply_markup=back_markup_for(chat_id),
        )
        return None
    if not is_admin(deps.settings, user_id) and not deps.settings.bot.unlimited:
        allowed, retry_after = deps.rate_limiter.check(user_id)
        if not allowed:
            await bot.send_message(
                chat_id,
                f"⏳ کمی آرام‌تر! لطفاً {_fa_num(int(round(float(retry_after))))} ثانیه بعد دوباره بفرست.",
                reply_markup=back_markup_for(chat_id),
            )
            return None
    # نشانه‌گذاری همگام پیش از await روی lock تا دو پیام هم‌زمان هر دو وارد صف نشوند.
    state["busy"] = True
    try:
        async with lock:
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
            final_text = ""
            in_tool_phase = False
            try:
                if content is not None and deps.vision_graph is not None:
                    active_graph = deps.vision_graph
                elif force_spec:
                    active_graph = await _graph_for_spec(deps, force_spec)
                else:
                    saved_spec = stored.get("model_spec")
                    valid_specs = {spec for spec, _ in user_model_options(deps.settings)}
                    if saved_spec and saved_spec in valid_specs and saved_spec != deps.settings.models.main:
                        active_graph = await _graph_for_spec(deps, saved_spec)
                    else:
                        active_graph = deps.graph
                if stream_text:
                    await streamer.start(reply_markup=stop_keyboard())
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
                            await streamer.update("🔍 در حال جستجو و بررسی منابع…", force=True)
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
                    last_message = graph_state.values["messages"][-1]
                    content = getattr(last_message, "content", "")
                    if isinstance(content, list):
                        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                    final_text = content or ""
                if stream_text:
                    nav_markup = chat_nav_keyboard() if chat_id > 0 else None
                    await streamer.finish(final_text, reply_markup=nav_markup)
                state.pop("last_failed_text", None)
                return final_text
            except Exception:
                logger.exception("agent invocation failed for chat %s", chat_id)
                state["last_failed_text"] = text
                if stream_text:
                    try:
                        await streamer.cancel()
                    except Exception:
                        logger.debug("streamer cancel failed for chat %s", chat_id, exc_info=True)
                await bot.send_message(
                    chat_id,
                    "⚠️ سرویس موقتاً در دسترس نیست. لطفاً چند لحظه بعد دوباره امتحان کنید.",
                    reply_markup=retry_keyboard(),
                )
                return None
            finally:
                state.pop("stop", None)
    finally:
        state.pop("busy", None)


async def on_new(deps: Deps, chat_id: int) -> str:
    deps.user_state.setdefault(chat_id, {})["thread_suffix"] = uuid4().hex[:8]
    return "🆕 گفتگوی جدید شروع شد. چطور کمکت کنم؟"


async def on_weekly(deps: Deps, user_id: int) -> str:
    """کارت «هفتهٔ من»: جمع‌بندی ۷ روز اخیر کاربر از اعتبار، مصرف مدل، حافظه و یادآورها."""
    week_ago = time.time() - 7 * 86400
    lines = ["📊 هفتهٔ تو", ""]
    if deps.credits is not None:
        balance = await deps.credits.balance(user_id)
        history = await deps.credits.history(user_id, 200)
        spent = -sum(r["delta"] for r in history if r["delta"] < 0 and r["ts"] >= week_ago)
        earned = sum(r["delta"] for r in history if r["delta"] > 0 and r["ts"] >= week_ago)
        lines.append(f"⭐ اعتبار: {_fa_num(balance)} واحد")
        lines.append(f"↘ مصرف این هفته: {_fa_num(spent)} · ↗ دریافتی: {_fa_num(earned)}")
    if deps.usage_store is not None and hasattr(deps.usage_store, "user_summary"):
        usage = await deps.usage_store.user_summary(user_id, 7)
        if usage["calls"]:
            lines.append(
                f"🤖 گفتگو با مدل: {_fa_num(usage['calls'])} نوبت · {_fa_num(usage['total'])} توکن"
            )
    facts: list = []
    if deps.memory is not None:
        facts = await deps.memory.list_facts(user_id, limit=1000)
    new_facts = sum(1 for f in facts if f.created_at.timestamp() >= week_ago)
    lines.append(f"🧠 حافظه: {_fa_num(len(facts))} خاطره ({_fa_num(new_facts)} جدید این هفته)")
    if deps.docs is not None:
        lines.append(f"📚 اسناد ذخیره‌شده: {_fa_num(len(await deps.docs.list(user_id)))}")
    if deps.reminders is not None:
        active = [r for r in await deps.reminders.list_for_user(user_id) if r.enabled]
        lines.append(f"⏰ یادآورهای فعال: {_fa_num(len(active))}")
    feedback_store = getattr(deps, "feedback", None)
    if feedback_store is not None:
        fb_counts = await feedback_store.user_counts(user_id, 7)
        if fb_counts["up"] or fb_counts["down"]:
            lines.append(
                f"💬 بازخورد این هفته: 👍 {_fa_num(fb_counts['up'])} · 👎 {_fa_num(fb_counts['down'])}"
            )
    lines.append("\nجزئیات هر بخش از منوی اصلی در دسترس است.")
    return "\n".join(lines)


async def transform_style(deps: Deps, text: str, style: str) -> str:
    """تبدیل لحن متن (رسمی/محاوره‌ای) با مدل utility؛ معنای متن حفظ می‌شود."""
    from agenttg.models_registry import build_utility_model

    brief = (
        "رسمی و ادبی، با حفظ دقیق معنا"
        if style == "formal"
        else "محاوره‌ای و خودمانیِ طبیعی و روان، با حفظ دقیق معنا"
    )
    model = build_utility_model(deps.settings)
    result = await model.ainvoke(
        [
            (
                "human",
                f"متن زیر را به فارسی {brief} بازنویسی کن و فقط نسخهٔ بازنویسی‌شده را برگردان:\n\n{text[:4000]}",
            )
        ]
    )
    out = getattr(result, "content", "") or ""
    if isinstance(out, list):
        out = "".join(b.get("text", "") for b in out if isinstance(b, dict))
    return str(out).strip() or text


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
            previous_graph = deps.graph
            previous_vision = deps.vision_graph
            deps.settings.models.main = model_spec
            try:
                new_graph = await build_graph(deps.settings, deps.checkpointer, deps.store)
                vision_spec = deps.settings.models.vision_model
                if vision_spec and vision_spec != model_spec:
                    from agenttg.models_registry import build_model_for_spec

                    new_vision = await build_graph(
                        deps.settings, deps.checkpointer, deps.store,
                        model=build_model_for_spec(deps.settings, vision_spec),
                    )
                else:
                    new_vision = None
                # فقط پس از ساخته‌شدن هر دو گراف، وضعیت زنده را جایگزین کن.
                deps.graph = new_graph
                deps.vision_graph = new_vision
            except Exception:
                deps.settings.models.main = previous_main
                deps.graph = previous_graph
                deps.vision_graph = previous_vision
                raise
    except ConfigError:
        return "فرمت مدل نامعتبر است. نمونهٔ درست: 1xai:gpt-4o-mini"
    except Exception as exc:
        logger.warning("model switch to %s failed: %s", model_spec, exc)
        return "⚠️ تغییر مدل ناموفق بود؛ مدل قبلی حفظ شد."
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
    model_spec: str | None = None,
) -> str:
    if voice_mode is None and language is None and briefing_enabled is None and persona_tone is None and model_spec is None:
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
    if model_spec is not None:
        lines.append(f"🤖 مدل من: {model_label(model_spec)}")
    lines.append("\nمقدارها را با دکمه تغییر بده؛ ذخیره‌سازی فوری است.")
    return "\n".join(lines)


async def on_status(deps: Deps) -> str:
    lines = [
        "🟢 ربات فعال است",
        f"مدل اصلی: {deps.settings.models.main}",
        f"مدل کمکی: {deps.settings.models.utility}",
        f"حالت صوتی پیش‌فرض: {deps.settings.voice.mode}",
        f"پنل وب: {'فعال' if deps.settings.webapp.enabled else 'غیرفعال'}",
        f"سرویس صوتی: {deps.settings.voice.cilla_base_url}",
    ]
    store = getattr(deps, "settings_store", None)
    if store is not None and hasattr(store, "known_user_stats"):
        try:
            stats = await store.known_user_stats()
            lines.append(
                f"👥 کاربران: {_fa_num(stats['total'])} "
                f"(فعال ۲۴س: {_fa_num(stats['active_24h'])})"
            )
        except Exception as exc:
            logger.debug("status known stats failed: %s", exc)
    return "\n".join(lines)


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
