"""Three-tier action safety model: read / write_chat / sensitive (default: sensitive)."""
from __future__ import annotations

ACTION_LEVELS: dict[str, str] = {
    "get_chat_info": "read",
    "get_message": "read",
    "get_chat_members": "read",
    "search_chat_history": "read",
    "chat_stats": "read",
    "send_message": "write_chat",
    "reply": "write_chat",
    "react": "write_chat",
    "send_poll": "write_chat",
    "edit_message": "write_chat",
    "send_photo": "write_chat",
    "send_file": "write_chat",
    "send_voice": "write_chat",
    "pin_message": "sensitive",
    "unpin_message": "sensitive",
    "delete_messages": "sensitive",
    "forward_messages": "sensitive",
    "ban_member": "sensitive",
    "unban_member": "sensitive",
    "mute_member": "sensitive",
    "set_chat_title": "sensitive",
    "set_chat_description": "sensitive",
    "set_chat_permissions": "sensitive",
    "send_to_other_chat": "sensitive",
}


def classify(action: str) -> str:
    return ACTION_LEVELS.get(action, "sensitive")
