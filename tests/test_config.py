
import pytest

from agenttg.config import ConfigError, load_settings
from tests.conftest import make_yaml_with


def test_load_settings_resolves_env(config_path):
    s = load_settings(config_path)
    assert s.bot.token == "123:ABC"
    assert 222 in s.bot.allowed_user_ids
    assert s.models.main == "openai:gpt-4o-mini"
    assert s.models.fallbacks == ["anthropic:claude-haiku-4-5"]
    assert s.voice.mode == "off"


def test_missing_env_raises_persian(tmp_path, monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        load_settings(make_yaml_with("${BOT_TOKEN}", tmp_path))


def test_openai_compatible_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "t")
    monkeypatch.setenv("LOCAL_LLM_KEY", "sk-local")
    cfg = make_yaml_with("${BOT_TOKEN}", tmp_path)
    cfg.write_text(
        cfg.read_text(encoding="utf-8")
        .replace("main: openai:gpt-4o-mini", "main: openai-compatible:qwen")
        .replace("base_url: null", "base_url: http://localhost:11434/v1"),
        encoding="utf-8",
    )
    s = load_settings(cfg)
    assert s.models.main == "openai-compatible:qwen"
    assert s.models.base_url == "http://localhost:11434/v1"


def test_optional_tavily_missing_resolves_none(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "t")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    cfg = make_yaml_with("${BOT_TOKEN}", tmp_path)
    cfg.write_text(
        cfg.read_text(encoding="utf-8").replace("tavily_api_key: null", "tavily_api_key: ${TAVILY_API_KEY}"),
        encoding="utf-8",
    )
    s = load_settings(cfg)
    assert s.tools.tavily_api_key is None


def test_load_env_file(tmp_path, monkeypatch):
    import os

    from agenttg.main import load_env_file

    monkeypatch.delenv("MY_TEST_VAR", raising=False)
    env = tmp_path / ".env"
    env.write_text("MY_TEST_VAR=hello\n# comment\n\n", encoding="utf-8")
    load_env_file(env)
    assert os.environ["MY_TEST_VAR"] == "hello"


def test_load_env_file_with_bom(tmp_path, monkeypatch):
    import os

    from agenttg.main import load_env_file

    monkeypatch.delenv("BOT_TOKEN", raising=False)
    env = tmp_path / ".env"
    env.write_bytes(b"\xef\xbb\xbfBOT_TOKEN=abc\n")
    load_env_file(env)
    assert os.environ["BOT_TOKEN"] == "abc"
