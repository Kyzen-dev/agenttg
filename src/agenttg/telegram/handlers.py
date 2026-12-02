"""Handler logic, decoupled from PTB (Cilla bot.py pattern: pure async + thin adapters)."""
from __future__ import annotations

import logging
from uuid import uuid4

from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps, build_graph, thread_id_for
from agenttg.config import ConfigError
from agenttg.streaming import ResponseStreamer
from agenttg.telegram.auth import is_admin
from agenttg.telegram.keyboards import (
    memory_keyboard,
    retry_keyboard,
    start_keyboard,
    stop_keyboard,
)

logger = logging.getLogger(__name__)

START_TEXT = (
    "سلام 👋 من دستیار هوشمند توییست.\n"
    "می‌تونی سؤال بپرسی، تحقیق کنم، چیزهای مهم رو به‌خاطر بسپارم و باهات صوتی صحبت کنم.\n"
    "یک نمونه بفرست: «آخرین خبرهای AI رو با منبع بگو» یا از دکمه‌های پایین شروع کن."
)
HELP_TEXT = (
    "❓ راهنمای سریع\n\n"
    "💬 گفتگو: متن یا ویس بفرست؛ می‌تونی وسط تولید جواب، ⛔ توقف را بزنی.\n"
    "🔍 تحقیق: «آخرین خبرهای AI رو با منبع بگو»\n"
    "🧠 حافظه: «یادت باشه قهوه دوست دارم» — مشاهده و حذف با /memory\n"
    "🎙 صدا: /voice off|auto|on — در auto ویس بفرستی، صوتی جواب می‌گیری.\n"
    "🆕 گفتگوی تازه: /new\n"
    "👥 گروه: منشن یا ریپلای کن؛ برای پین/حذف، ربات باید ادمین باشد.\n"
    "🎛 پنل وب: از دکمهٔ کنار فیلد پیام یا دکمهٔ پنل در صفحهٔ شروع."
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


async def on_text(deps: Deps, chat_id: int, user_id: int, text: str, bot, stream_text: bool = True) -> str | None:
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
        streamer = ResponseStreamer(bot, chat_id)
        if stream_text:
            await streamer.start(reply_markup=stop_keyboard())
        config = {"configurable": {"thread_id": current_thread(deps, chat_id)}}
        context = {"user_id": user_id, "chat_id": chat_id, "reminder_store": deps.reminders, "doc_store": deps.docs}
        final_text = ""
        in_tool_phase = False
        try:
            async for token, meta in deps.graph.astream(
                {"messages": [("user", text)]}, config=config, context=context, stream_mode="messages"
            ):
                if state.get("stop"):
                    await streamer.cancel()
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
                graph_state = await deps.graph.aget_state(config)
                final_text = graph_state.values["messages"][-1].content
            if stream_text:
                await streamer.finish(final_text)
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
    return True


async def on_model_set(deps: Deps, model_spec: str, user_id: int) -> str:
    if not is_admin(deps.settings, user_id):
        return "⛔ فقط مالک می‌تواند مدل را عوض کند."
    try:
        async with deps.lock_for(user_id):
            deps.settings.models.main = model_spec
            deps.graph = await build_graph(deps.settings, deps.checkpointer, deps.store)
    except ConfigError:
        return "فرمت مدل نامعتبر است. نمونهٔ درست: openai:gpt-4o-mini یا openai-compatible:author/model"
    return f"🤖 مدل به «{model_spec}» تغییر کرد."


def settings_text() -> str:
    return "⚙️ تنظیمات · خانه › تنظیمات\nمقدارها را با دکمه تغییر بده؛ ذخیره‌سازی فوری است."


async def on_status(deps: Deps) -> str:
    return (
        "🟢 ربات فعال است\n"
        f"مدل اصلی: {deps.settings.models.main}\n"
        f"مدل کمکی: {deps.settings.models.utility}\n"
        f"سرویس صوتی: {deps.settings.voice.cilla_base_url}"
    )


__all__ = [
    "START_TEXT",
    "HELP_TEXT",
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
