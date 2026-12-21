"""Document upload/list/delete handlers."""
from __future__ import annotations

import asyncio
from pathlib import Path

from telegram import InlineKeyboardMarkup

from agenttg.agent import Deps
from agenttg.docs.extract import DocumentError, extract_text
from agenttg.telegram.keyboards import back_row


def _back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([back_row()])


async def on_document(deps: Deps, user_id: int, chat_id: int, path: Path, bot) -> None:
    if deps.docs is None:
        await bot.send_message(chat_id, "انبار اسناد در دسترس نیست.", reply_markup=_back_markup())
        return
    try:
        pages = await asyncio.to_thread(extract_text, Path(path))
    except DocumentError as exc:
        await bot.send_message(chat_id, f"📄 {exc}", reply_markup=_back_markup())
        return
    if not pages:
        await bot.send_message(chat_id, "📄 متن قابل خواندنی در سند پیدا نکردم.", reply_markup=_back_markup())
        return
    doc_id = await deps.docs.add(user_id, Path(path).name, pages)
    await bot.send_message(
        chat_id,
        f"✅ سند «{Path(path).name}» با {len(pages)} بخش ذخیره شد.\n"
        f"برای پرسیدن سؤال از آن، کافی است بپرسی — من با نقل قول جواب میدهم.\n"
        f"برای حذف: /forgetdoc {doc_id}",
        reply_markup=_back_markup(),
    )


async def on_docs(deps: Deps, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    rows = await deps.docs.list(user_id)
    if not rows:
        return "هیچ سندی آپلود نکردی. PDF، TXT یا DOCX بفرست.", _back_markup()
    lines = [f"#{r['id']} {r['name']}" for r in rows]
    return "📚 اسناد تو:\n" + "\n".join(lines), _back_markup()


async def on_forgetdoc(deps: Deps, doc_id: int, user_id: int) -> bool:
    return await deps.docs.delete(doc_id, user_id)
