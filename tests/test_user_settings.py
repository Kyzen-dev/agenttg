"""Per-user settings survive restarts (SQLite, not user_state)."""
from agenttg.telegram.handlers import on_settings_toggle
from agenttg.user_settings import UserSettingsStore
from tests.test_telegram_handlers import make_deps


async def test_store_roundtrip(tmp_path):
    store = UserSettingsStore(tmp_path / "settings.db")
    await store.setup()
    assert await store.get(1) == {}

    await store.set(1, voice_mode="on")
    assert await store.get(1) == {"voice_mode": "on"}

    await store.set(1, voice_mode="auto", tts_model="lite")
    values = await store.get(1)
    assert values["voice_mode"] == "auto"
    assert values["tts_model"] == "lite"
    assert await store.get(2) == {}


async def test_briefing_preference_columns_roundtrip(tmp_path):
    store = UserSettingsStore(tmp_path / "settings.db")
    await store.setup()
    await store.set(
        5,
        briefing_enabled="on",
        briefing_sections="none",
        briefing_news_count="3",
        briefing_city="isfahan",
    )
    values = await store.get(5)
    assert values["briefing_sections"] == "none"
    assert values["briefing_news_count"] == "3"
    assert values["briefing_city"] == "isfahan"
    await store.set(5, briefing_enabled="off")
    assert (await store.get(5))["briefing_enabled"] == "off"


async def test_known_users_registry_tracks_touch_and_delete(tmp_path):
    store = UserSettingsStore(tmp_path / "settings.db")
    await store.setup()
    await store.touch_user(10)
    await store.touch_user(20)
    await store.touch_user(10)
    assert await store.list_known_users() == [10, 20]
    await store.set(10, voice_mode="on")
    assert await store.delete_user(10) is True
    assert await store.list_known_users() == [20]


async def test_toggle_persists(settings, tmp_path):
    deps = make_deps(settings)
    deps.settings_store = UserSettingsStore(tmp_path / "settings.db")
    await deps.settings_store.setup()

    assert await on_settings_toggle(deps, "on", 111) is True
    assert (await deps.settings_store.get(111))["voice_mode"] == "on"
    assert await on_settings_toggle(deps, "bad", 111) is False
