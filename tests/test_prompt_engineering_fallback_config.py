from agenttg.config import ConfigError
from agenttg.images.prompt_engineering import engineer_image_prompt


async def test_config_error_falls_back(monkeypatch):
    def broken(settings):
        raise ConfigError("bad model")

    monkeypatch.setattr("agenttg.images.prompt_engineering.build_utility_model", broken)
    out = await engineer_image_prompt("گربه", settings=object())
    assert "گربه" in out
    assert "سینمایی" in out
