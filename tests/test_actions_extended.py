"""Extended telegram-actions tests: missing tools, dry-run, idempotency, rate limit, formatting."""
import asyncio
from types import SimpleNamespace

import aiosqlite
from fastmcp import Client

from agenttg.telegram_actions.approvals import ApprovalManager
from agenttg.telegram_actions.audit import AuditLog
from agenttg.telegram_actions.journal import MessageJournal
from agenttg.telegram_actions.server import actions_db_path, build_server


class FakeBot:
    def __init__(self, fail_chat_ids=()):
        self.calls: list[tuple[str, dict]] = []
        self.fail_chat_ids = set(fail_chat_ids)

    def named(self, name: str) -> list[dict]:
        return [payload for cname, payload in self.calls if cname == name]

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, reply_to_message_id=None, **kw):
        if chat_id in self.fail_chat_ids:
            raise RuntimeError("chat not found")
        self.calls.append(("send_message", {
            "chat_id": chat_id, "text": text, "reply_markup": reply_markup,
            "parse_mode": parse_mode, "reply_to_message_id": reply_to_message_id,
        }))
        return SimpleNamespace(message_id=len(self.calls))

    async def edit_message_text(self, text=None, chat_id=None, message_id=None, parse_mode=None, reply_markup=None, **kw):
        self.calls.append(("edit_message_text", {
            "text": text, "chat_id": chat_id, "message_id": message_id,
            "parse_mode": parse_mode, "reply_markup": reply_markup,
        }))
        return SimpleNamespace(message_id=message_id or 1)

    async def copy_message(self, chat_id, from_chat_id, message_id, **kw):
        self.calls.append(("copy_message", {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_id": message_id}))
        return SimpleNamespace(message_id=99)

    async def send_photo(self, chat_id, photo, caption=None, parse_mode=None, **kw):
        self.calls.append(("send_photo", {"chat_id": chat_id, "photo": photo, "caption": caption, "parse_mode": parse_mode}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_document(self, chat_id, document, caption=None, parse_mode=None, **kw):
        self.calls.append(("send_document", {"chat_id": chat_id, "document": document, "caption": caption}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_video(self, chat_id, video, caption=None, parse_mode=None, **kw):
        self.calls.append(("send_video", {"chat_id": chat_id, "video": video, "caption": caption}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_voice(self, chat_id, voice, caption=None, parse_mode=None, **kw):
        self.calls.append(("send_voice", {"chat_id": chat_id, "voice": voice, "caption": caption}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_audio(self, chat_id, audio, caption=None, parse_mode=None, **kw):
        self.calls.append(("send_audio", {"chat_id": chat_id, "audio": audio, "caption": caption}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_media_group(self, chat_id, media, **kw):
        self.calls.append(("send_media_group", {"chat_id": chat_id, "media": list(media)}))
        return tuple(SimpleNamespace(message_id=i + 1) for i in range(len(media)))

    async def send_location(self, chat_id, latitude, longitude, **kw):
        self.calls.append(("send_location", {"chat_id": chat_id, "latitude": latitude, "longitude": longitude}))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_contact(self, chat_id, phone_number, first_name, last_name=None, **kw):
        self.calls.append(("send_contact", {
            "chat_id": chat_id, "phone_number": phone_number,
            "first_name": first_name, "last_name": last_name,
        }))
        return SimpleNamespace(message_id=len(self.calls))

    async def get_chat(self, chat_id):
        return SimpleNamespace(id=chat_id, title="گروه تست", type="group")

    async def get_chat_member_count(self, chat_id):
        return 12

    async def get_chat_administrators(self, chat_id):
        return [SimpleNamespace(
            user=SimpleNamespace(id=111, username="owner", first_name="مالک"),
            status="administrator",
        )]

    async def get_me(self):
        return SimpleNamespace(id=999, username="TestBot", first_name="ربات")

    async def get_chat_history_marker(self):
        return None

    async def set_message_reaction(self, chat_id, message_id, reaction=None):
        self.calls.append(("set_message_reaction", {"chat_id": chat_id, "message_id": message_id, "reaction": reaction}))
        return True

    async def send_poll(self, chat_id, question, options):
        self.calls.append(("send_poll", {"chat_id": chat_id, "question": question, "options": options}))
        return SimpleNamespace(message_id=len(self.calls))

    async def pin_chat_message(self, chat_id, message_id, **kw):
        self.calls.append(("pin_chat_message", {"chat_id": chat_id, "message_id": message_id}))

    async def unpin_chat_message(self, chat_id, message_id, **kw):
        self.calls.append(("unpin_chat_message", {"chat_id": chat_id, "message_id": message_id}))

    async def delete_message(self, chat_id, message_id, **kw):
        self.calls.append(("delete_message", {"chat_id": chat_id, "message_id": message_id}))

    async def forward_messages(self, chat_id, from_chat_id, message_ids, **kw):
        self.calls.append(("forward_messages", {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_ids": message_ids}))

    async def ban_chat_member(self, chat_id, user_id, **kw):
        self.calls.append(("ban_chat_member", {"chat_id": chat_id, "user_id": user_id}))

    async def unban_chat_member(self, chat_id, user_id, **kw):
        self.calls.append(("unban_chat_member", {"chat_id": chat_id, "user_id": user_id}))

    async def restrict_chat_member(self, chat_id, user_id, permissions, until_date=None, **kw):
        self.calls.append(("restrict_chat_member", {
            "chat_id": chat_id, "user_id": user_id, "permissions": permissions, "until_date": until_date,
        }))
        return True

    async def set_chat_title(self, chat_id, title, **kw):
        self.calls.append(("set_chat_title", {"chat_id": chat_id, "title": title}))

    async def set_chat_description(self, chat_id, description, **kw):
        self.calls.append(("set_chat_description", {"chat_id": chat_id, "description": description}))

    async def set_chat_photo(self, chat_id, photo, **kw):
        self.calls.append(("set_chat_photo", {"chat_id": chat_id, "photo": photo}))

    async def set_chat_permissions(self, chat_id, permissions, **kw):
        self.calls.append(("set_chat_permissions", {"chat_id": chat_id, "permissions": permissions}))

    async def create_chat_invite_link(self, chat_id, **kw):
        self.calls.append(("create_chat_invite_link", {"chat_id": chat_id, **kw}))
        return SimpleNamespace(invite_link="https://t.me/+Invite123")

    async def revoke_chat_invite_link(self, chat_id, invite_link, **kw):
        self.calls.append(("revoke_chat_invite_link", {"chat_id": chat_id, "invite_link": invite_link}))
        return SimpleNamespace(invite_link=invite_link)

    async def set_my_commands(self, commands, **kw):
        self.calls.append(("set_my_commands", {"commands": list(commands)}))

    async def set_my_description(self, description, **kw):
        self.calls.append(("set_my_description", {"description": description}))

    async def set_my_short_description(self, description, **kw):
        self.calls.append(("set_my_short_description", {"description": description}))

    async def set_my_profile_photo(self, photo, **kw):
        self.calls.append(("set_my_profile_photo", {"photo": photo}))


async def _server(settings, tmp_path, **kwargs):
    settings.db.sqlite_path = tmp_path / "core.db"
    bot = FakeBot(kwargs.pop("fail_chat_ids", ()))
    mcp = await build_server(settings, bot=bot, **kwargs)
    return mcp, bot


async def _pending_id(tmp_path):
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    for _ in range(60):
        async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
            async with db.execute("SELECT id FROM approvals WHERE status='pending' ORDER BY id LIMIT 1") as cur:
                row = await cur.fetchone()
        if row:
            return row[0], approvals
        await asyncio.sleep(0.05)
    raise AssertionError("approval request was not created")


async def _run_sensitive(settings, tmp_path, tool, arguments, approved=True):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool(tool, arguments))
        approval_id, approvals = await _pending_id(tmp_path)
        await approvals.resolve(approval_id, approved, approver_id=111)
        result = await task
    return result, bot


# --- formatting -----------------------------------------------------------

def test_split_message_respects_limit_and_utf16():
    from agenttg.telegram_actions.formatting import split_message

    chunks = split_message("الف\n" * 1500)
    assert len(chunks) >= 2
    assert all(len(c.encode("utf-16-le")) // 2 <= 4096 for c in chunks)
    assert "الف" in chunks[-1]

    emoji_chunks = split_message("😀" * 4096)
    assert len(emoji_chunks) == 2
    assert all(len(c.encode("utf-16-le")) // 2 <= 4096 for c in emoji_chunks)


# --- safety classification ------------------------------------------------

def test_safety_levels_extended():
    from agenttg.telegram_actions.safety import classify

    assert classify("get_me") == "read"
    assert classify("get_recent_media") == "read"
    assert classify("get_message") == "read"
    assert classify("send_with_buttons") == "write_chat"
    assert classify("send_photo") == "write_chat"
    assert classify("send_file") == "write_chat"
    assert classify("send_video") == "write_chat"
    assert classify("send_voice") == "write_chat"
    assert classify("send_audio") == "write_chat"
    assert classify("send_album") == "write_chat"
    assert classify("send_location") == "write_chat"
    assert classify("send_contact") == "write_chat"
    assert classify("copy_message") == "write_chat"
    for name in (
        "create_invite_link", "revoke_invite_link", "mute_member",
        "set_chat_description", "set_chat_photo", "set_chat_permissions",
        "set_bot_commands", "set_my_description", "set_profile_photo",
    ):
        assert classify(name) == "sensitive", name


# --- messaging tools ------------------------------------------------------

async def test_send_message_splits_long_text_with_html_parse_mode(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    text = "سلام دنیا\n" * 700
    async with Client(mcp) as client:
        result = await client.call_tool(
            "send_message",
            {"chat_id": 111, "text": text, "requester_id": 222, "requester_chat_id": 111},
        )
    assert "✅" in result.data
    sent = bot.named("send_message")
    assert len(sent) >= 2
    assert all(s["parse_mode"] == "HTML" for s in sent)
    assert all(len(s["text"].encode("utf-16-le")) // 2 <= 4096 for s in sent)


async def test_send_with_buttons_keyboard_on_last_chunk(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    text = "خط\n" * 2500
    buttons = [[{"text": "گوگل", "url": "https://example.com"}]]
    async with Client(mcp) as client:
        result = await client.call_tool(
            "send_with_buttons",
            {"chat_id": 111, "text": text, "buttons": buttons, "requester_id": 222, "requester_chat_id": 111},
        )
    assert "✅" in result.data
    sent = bot.named("send_message")
    assert len(sent) >= 2
    assert sent[-1]["reply_markup"] is not None
    assert sent[0]["reply_markup"] is None
    kb = sent[-1]["reply_markup"]
    assert kb.inline_keyboard[0][0].text == "گوگل"
    assert kb.inline_keyboard[0][0].url == "https://example.com"


async def test_send_with_buttons_rejects_bad_button_values(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        bad_url = await client.call_tool(
            "send_with_buttons",
            {
                "chat_id": 111, "text": "سلام",
                "buttons": [[{"text": "بد", "url": "javascript:alert(1)"}]],
                "requester_id": 222, "requester_chat_id": 111,
            },
        )
        long_cb = await client.call_tool(
            "send_with_buttons",
            {
                "chat_id": 111, "text": "سلام",
                "buttons": [[{"text": "بد", "callback_data": "x" * 65}]],
                "requester_id": 222, "requester_chat_id": 111,
            },
        )
    assert "⚠️" in bad_url.data
    assert "⚠️" in long_cb.data
    assert bot.named("send_message") == []


async def test_edit_and_copy_message(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        edited = await client.call_tool(
            "edit_message",
            {"chat_id": 111, "message_id": 5, "text": "<b>ویرایش</b>", "requester_id": 222, "requester_chat_id": 111},
        )
        copied = await client.call_tool(
            "copy_message",
            {"chat_id": 111, "from_chat_id": -100, "message_id": 8, "requester_id": 222, "requester_chat_id": 111},
        )
    assert "✏️" in edited.data
    assert "📋" in copied.data
    edit = bot.named("edit_message_text")[0]
    assert edit["parse_mode"] == "HTML"
    assert edit["message_id"] == 5
    assert bot.named("copy_message")[0]["from_chat_id"] == -100


async def test_reply_uses_html_and_reply_to(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "reply",
            {"chat_id": 111, "message_id": 7, "text": "<b>پاسخ</b>", "requester_id": 222, "requester_chat_id": 111},
        )
    assert "✅" in result.data
    sent = bot.named("send_message")[0]
    assert sent["reply_to_message_id"] == 7
    assert sent["parse_mode"] == "HTML"


async def test_media_tools_validate_refs_and_send(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        local = await client.call_tool(
            "send_photo",
            {"chat_id": 111, "photo": r"C:\Users\g\secret.png", "requester_id": 222, "requester_chat_id": 111},
        )
        assert "⚠️" in local.data
        assert bot.named("send_photo") == []

        photo_url = await client.call_tool(
            "send_photo",
            {"chat_id": 111, "photo": "https://example.com/a.jpg", "caption": "عکس", "requester_id": 222, "requester_chat_id": 111},
        )
        photo_fid = await client.call_tool(
            "send_photo",
            {"chat_id": 111, "photo": "AgACAgQAAxkBAAI", "requester_id": 222, "requester_chat_id": 111},
        )
        assert "🖼" in photo_url.data and "🖼" in photo_fid.data
        assert len(bot.named("send_photo")) == 2

        doc = await client.call_tool(
            "send_file",
            {"chat_id": 111, "document": "https://example.com/a.pdf", "requester_id": 222, "requester_chat_id": 111},
        )
        video = await client.call_tool(
            "send_video",
            {"chat_id": 111, "video": "https://example.com/a.mp4", "requester_id": 222, "requester_chat_id": 111},
        )
        voice = await client.call_tool(
            "send_voice",
            {"chat_id": 111, "voice": "https://example.com/a.ogg", "requester_id": 222, "requester_chat_id": 111},
        )
        audio = await client.call_tool(
            "send_audio",
            {"chat_id": 111, "audio": "https://example.com/a.mp3", "requester_id": 222, "requester_chat_id": 111},
        )
        assert "📄" in doc.data and "🎬" in video.data and "🎙" in voice.data and "🎵" in audio.data

        bad_album = await client.call_tool(
            "send_album",
            {
                "chat_id": 111,
                "media": [{"type": "photo", "media": "https://example.com/1.jpg"}],
                "requester_id": 222, "requester_chat_id": 111,
            },
        )
        assert "⚠️" in bad_album.data
        album = await client.call_tool(
            "send_album",
            {
                "chat_id": 111,
                "media": [
                    {"type": "photo", "media": "https://example.com/1.jpg", "caption": "یک"},
                    {"type": "document", "media": "https://example.com/2.pdf"},
                ],
                "requester_id": 222, "requester_chat_id": 111,
            },
        )
        assert "🖼" in album.data
        group = bot.named("send_media_group")[0]
        assert len(group["media"]) == 2

        bad_loc = await client.call_tool(
            "send_location",
            {"chat_id": 111, "latitude": 91, "longitude": 51, "requester_id": 222, "requester_chat_id": 111},
        )
        assert "⚠️" in bad_loc.data
        loc = await client.call_tool(
            "send_location",
            {"chat_id": 111, "latitude": 35.7, "longitude": 51.4, "requester_id": 222, "requester_chat_id": 111},
        )
        assert "📍" in loc.data

        contact = await client.call_tool(
            "send_contact",
            {
                "chat_id": 111, "phone_number": "+989121234567", "first_name": "علی",
                "requester_id": 222, "requester_chat_id": 111,
            },
        )
        assert "👤" in contact.data
        assert bot.named("send_contact")[0]["phone_number"] == "+989121234567"


async def test_direct_send_failure_returns_persian_error(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path, fail_chat_ids={111})
    async with Client(mcp) as client:
        result = await client.call_tool(
            "send_message",
            {"chat_id": 111, "text": "سلام", "requester_id": 222, "requester_chat_id": 111},
        )
    assert "خطا" in result.data
    rows = await AuditLog(str(tmp_path / "actions.db")).recent(1)
    assert rows[0]["result"] == "failed"


# --- read tools -----------------------------------------------------------

async def test_read_tools_journal_members_and_media(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    journal = MessageJournal(actions_db_path(settings))
    await journal.setup()
    await journal.record(-100, 5, "علی", "سلام گروه", user_id=222)
    await journal.record(-100, 6, "علی", "", user_id=222, kind="photo", meta="file-id-1")

    async with Client(mcp) as client:
        message = await client.call_tool(
            "get_message",
            {"chat_id": -100, "message_id": 5, "requester_id": 222, "requester_chat_id": -100},
        )
        assert message.data["text"] == "سلام گروه"

        denied = await client.call_tool(
            "get_message",
            {"chat_id": -100, "message_id": 5, "requester_id": 222, "requester_chat_id": 111},
        )
        assert "error" in denied.data

        media = await client.call_tool(
            "get_recent_media",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": -100},
        )
        assert "photo" in media.data
        assert "file-id-1" in media.data

        members = await client.call_tool(
            "get_chat_members",
            {"chat_id": -100, "requester_id": 222, "requester_chat_id": -100},
        )
        assert members.data["count"] == 12
        assert members.data["admins"][0]["id"] == 111

        me = await client.call_tool("get_me", {})
        assert me.data["username"] == "TestBot"


# --- dry-run / idempotency / rate limit ----------------------------------

async def test_dry_run_skips_execution_and_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        sent = await client.call_tool(
            "send_message",
            {
                "chat_id": 111, "text": "سلام", "requester_id": 222, "requester_chat_id": 111,
                "dry_run": True,
            },
        )
        pinned = await client.call_tool(
            "pin_message",
            {
                "chat_id": -100, "message_id": 3, "requester_id": 222, "requester_chat_id": 111,
                "dry_run": True,
            },
        )
    assert "🧪" in sent.data
    assert "🧪" in pinned.data
    assert bot.named("send_message") == []
    assert bot.named("pin_chat_message") == []
    async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
        async with db.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'") as cur:
            assert (await cur.fetchone())[0] == 0


async def test_dry_run_skips_admin_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "create_invite_link",
            {
                "chat_id": -100, "name": "دعوت", "requester_id": 222, "requester_chat_id": 111,
                "dry_run": True,
            },
        )
    assert "🧪" in result.data
    assert bot.named("create_chat_invite_link") == []


async def test_idempotency_key_blocks_duplicate_across_restarts(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        first = await client.call_tool(
            "send_message",
            {
                "chat_id": 111, "text": "یکبار", "requester_id": 222, "requester_chat_id": 111,
                "idempotency_key": "op-123",
            },
        )
    assert "✅" in first.data
    assert len(bot.named("send_message")) == 1

    mcp2, bot2 = await _server(settings, tmp_path)
    async with Client(mcp2) as client:
        second = await client.call_tool(
            "send_message",
            {
                "chat_id": 111, "text": "یکبار", "requester_id": 222, "requester_chat_id": 111,
                "idempotency_key": "op-123",
            },
        )
    assert "تکراری" in second.data
    assert bot2.named("send_message") == []


async def test_rate_limit_per_tool(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path, rate_limit_per_minute=2)
    async with Client(mcp) as client:
        for i in range(2):
            ok = await client.call_tool(
                "send_message",
                {"chat_id": 111, "text": f"پیام {i}", "requester_id": 222, "requester_chat_id": 111},
            )
            assert "✅" in ok.data
        blocked = await client.call_tool(
            "send_message",
            {"chat_id": 111, "text": "سوم", "requester_id": 222, "requester_chat_id": 111},
        )
    assert "⏳" in blocked.data
    assert len(bot.named("send_message")) == 2


# --- admin & profile tools (sensitive) -----------------------------------

async def test_create_invite_and_revoke_require_approval(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool(
            "create_invite_link",
            {"chat_id": -100, "name": "دعوت", "requester_id": 222, "requester_chat_id": 111},
        ))
        approval_id, _ = await _pending_id(tmp_path)
        assert bot.named("create_chat_invite_link") == []
        await approvals.resolve(approval_id, True, approver_id=111)
        created = await task
        assert "https://t.me/+Invite123" in created.data

        task2 = asyncio.create_task(client.call_tool(
            "revoke_invite_link",
            {"chat_id": -100, "invite_link": "https://t.me/+Invite123", "requester_id": 222, "requester_chat_id": 111},
        ))
        approval_id2, _ = await _pending_id(tmp_path)
        # صبر تا درخواست دوم pending شود (اولی resolve شده)
        for _ in range(60):
            async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
                async with db.execute("SELECT MAX(id) FROM approvals WHERE status='pending'") as cur:
                    row = await cur.fetchone()
            if row and row[0] and row[0] != approval_id:
                approval_id2 = row[0]
                break
            await asyncio.sleep(0.05)
        await approvals.resolve(approval_id2, True, approver_id=111)
        revoked = await task2
        assert "باطل" in revoked.data


async def test_admin_mute_permissions_description(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool(
            "mute_member",
            {"chat_id": -100, "user_id": 222, "until_seconds": 600, "requester_id": 222, "requester_chat_id": 111},
        ))
        approval_id, _ = await _pending_id(tmp_path)
        await approvals.resolve(approval_id, True, approver_id=111)
        muted = await task
        assert "ساکت" in muted.data
        restrict = bot.named("restrict_chat_member")[0]
        assert restrict["user_id"] == 222 and restrict["until_date"] == 600

        inv = await client.call_tool(
            "set_chat_permissions",
            {
                "chat_id": -100, "permissions": {"can_send_messages": False, "bogus": True},
                "requester_id": 222, "requester_chat_id": 111, "dry_run": True,
            },
        )
        assert "⚠️" in inv.data

        task2 = asyncio.create_task(client.call_tool(
            "set_chat_description",
            {"chat_id": -100, "description": "توضیح تازه", "requester_id": 222, "requester_chat_id": 111},
        ))
        for _ in range(60):
            async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
                async with db.execute("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC LIMIT 1") as cur:
                    row = await cur.fetchone()
            if row:
                break
            await asyncio.sleep(0.05)
        await approvals.resolve(row[0], True, approver_id=111)
        described = await task2
        assert "✅" in described.data
        assert bot.named("set_chat_description")[0]["description"] == "توضیح تازه"


async def test_set_chat_photo_rejects_bad_url(settings, tmp_path):
    mcp, bot = await _server(settings, tmp_path)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "set_chat_photo",
            {"chat_id": -100, "photo": r"C:\secret.png", "requester_id": 222, "requester_chat_id": 111},
        )
    assert "⚠️" in result.data
    assert bot.named("set_chat_photo") == []


async def test_profile_tools(settings, tmp_path, monkeypatch):
    from agenttg.telegram_actions import server as server_module

    async def fake_download(url: str) -> bytes:
        assert url == "https://example.com/avatar.jpg"
        return b"fake-image-bytes"

    monkeypatch.setattr(server_module, "_download_photo", fake_download)

    mcp, bot = await _server(settings, tmp_path)
    approvals = ApprovalManager(str(tmp_path / "actions.db"))
    await approvals.setup()
    async with Client(mcp) as client:
        task = asyncio.create_task(client.call_tool(
            "set_bot_commands",
            {
                "commands": [{"command": "start", "description": "شروع"}],
                "requester_id": 222, "requester_chat_id": 111,
            },
        ))
        approval_id, _ = await _pending_id(tmp_path)
        await approvals.resolve(approval_id, True, approver_id=111)
        commands = await task
        assert "⚙️" in commands.data
        assert bot.named("set_my_commands")[0]["commands"][0].command == "start"

        task2 = asyncio.create_task(client.call_tool(
            "set_my_description",
            {"description": "دستیار فارسی", "requester_id": 222, "requester_chat_id": 111},
        ))
        for _ in range(60):
            async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
                async with db.execute("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC LIMIT 1") as cur:
                    row = await cur.fetchone()
            if row:
                break
            await asyncio.sleep(0.05)
        await approvals.resolve(row[0], True, approver_id=111)
        described = await task2
        assert "📝" in described.data
        assert bot.named("set_my_description")[0]["description"] == "دستیار فارسی"

        task3 = asyncio.create_task(client.call_tool(
            "set_profile_photo",
            {"photo": "https://example.com/avatar.jpg", "requester_id": 222, "requester_chat_id": 111},
        ))
        for _ in range(60):
            async with aiosqlite.connect(str(tmp_path / "actions.db")) as db:
                async with db.execute("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC LIMIT 1") as cur:
                    row = await cur.fetchone()
            if row:
                break
            await asyncio.sleep(0.05)
        await approvals.resolve(row[0], True, approver_id=111)
        photo = await task3
        assert "🖼" in photo.data
        assert bot.named("set_my_profile_photo")
