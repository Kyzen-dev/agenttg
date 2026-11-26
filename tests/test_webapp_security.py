import hashlib
import hmac
import time
from urllib.parse import urlencode

import pytest

from agenttg.webapp.security import InitDataError, validate_init_data

BOT_TOKEN = "123456:test-token"


def make_init_data(user_id=111, auth_date=None, tamper=False, token=BOT_TOKEN):
    auth_date = auth_date or int(time.time())
    pairs = {"auth_date": str(auth_date), "query_id": "q123", "user": f'{{"id":{user_id},"first_name":"علی"}}'}
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    signature = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if tamper:
        signature = "0" * 64
    return urlencode({**pairs, "hash": signature})


def test_valid_init_data_passes():
    user = validate_init_data(make_init_data(), BOT_TOKEN)
    assert user["id"] == 111


def test_tampered_hash_rejected():
    with pytest.raises(InitDataError):
        validate_init_data(make_init_data(tamper=True), BOT_TOKEN)


def test_old_auth_date_rejected():
    old = int(time.time()) - 90000
    with pytest.raises(InitDataError):
        validate_init_data(make_init_data(auth_date=old), BOT_TOKEN)
