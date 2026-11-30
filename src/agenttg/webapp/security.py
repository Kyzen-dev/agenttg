"""Telegram Mini App initData validation (official HMAC-SHA256 scheme)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


class InitDataError(Exception):
    """initData نامعتبر یا منقضی است."""


def validate_init_data(init_data: str, bot_token: str, max_age_s: int = 86400) -> dict:
    """Validate per https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app."""
    if not init_data:
        raise InitDataError("initData خالی است")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise InitDataError("hash موجود نیست")
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise InitDataError("امضای initData نامعتبر است")
    auth_date = int(pairs.get("auth_date", "0"))
    if time.time() - auth_date > max_age_s or auth_date - time.time() > 60:
        raise InitDataError("initData منقضی یا زمان آن نامعتبر است")
    try:
        return json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise InitDataError("user نامعتبر است") from exc
