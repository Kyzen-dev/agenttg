from fastapi.testclient import TestClient

from agenttg.webapp.api import create_webapp
from tests.test_telegram_handlers import make_deps
from tests.test_webapp_security import make_init_data


async def test_miniapp_rejects_user_not_in_allowlist(settings):
    settings.bot.public = False
    settings.bot.admin_ids = [111]
    settings.bot.allowed_user_ids = [111]
    deps = make_deps(settings)
    c = TestClient(create_webapp(deps))
    headers = {"X-Telegram-Init-Data": make_init_data(user_id=999, token=settings.bot.token)}
    r = c.get("/api/webapp/home", headers=headers)
    assert r.status_code == 403, r.text
    headers_admin = {"X-Telegram-Init-Data": make_init_data(user_id=111, token=settings.bot.token)}
    assert c.get("/api/webapp/home", headers=headers_admin).status_code == 200
