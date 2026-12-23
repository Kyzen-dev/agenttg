import pytest
from langchain_core.runnables import RunnableWithFallbacks
from langchain_openai import ChatOpenAI

from agenttg.config import ConfigError, load_settings
from agenttg.models_registry import build_main_model, build_model_for_spec, build_utility_model
from tests.conftest import make_yaml_with


def _settings(tmp_path, monkeypatch, main="openai:gpt-4o-mini"):
    monkeypatch.setenv("BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    cfg = make_yaml_with("${BOT_TOKEN}", tmp_path)
    cfg.write_text(
        cfg.read_text(encoding="utf-8").replace("main: openai:gpt-4o-mini", f"main: {main}"),
        encoding="utf-8",
    )
    return load_settings(cfg)


def test_openai_compatible_uses_base_url(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, main="openai-compatible:qwen")
    s.models.base_url = "http://localhost:11434/v1"
    model = build_main_model(s)
    # openai-compatible + fallback anthropic → RunnableWithFallbacks
    assert isinstance(model, RunnableWithFallbacks)
    main = model.runnable
    if hasattr(main, "bound"):  # with_retry wrapper
        main = main.bound
    assert isinstance(main, ChatOpenAI)
    assert main.openai_api_base == "http://localhost:11434/v1"
    assert main.model_name == "qwen"


def test_fallback_chain_order(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    model = build_main_model(s)
    assert isinstance(model, RunnableWithFallbacks)
    assert len(model.fallbacks) == 1


def test_no_fallbacks_returns_plain_model(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    s.models.fallbacks = []
    model = build_main_model(s)
    assert not isinstance(model, RunnableWithFallbacks)


def test_unknown_provider_raises_persian(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, main="unknown:foo")
    with pytest.raises(ConfigError, match="unknown:foo"):
        build_main_model(s)


def test_openai_compatible_keyless(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, main="openai-compatible:qwen")
    s.models.base_url = "http://localhost:11434/v1"
    s.models.utility = "openai-compatible:qwen"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    model = build_utility_model(s)
    main = model.runnable if hasattr(model, "runnable") else model
    assert isinstance(main, ChatOpenAI)


def test_main_model_supports_bind_tools_with_retry_and_fallbacks(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, main="openai-compatible:moonshotai/kimi-k3.1-pro:free")
    s.models.base_url = "https://api.numes.ai/api/v1"
    s.models.fallbacks = ["openai-compatible:z-ai/glm-5.3:free"]
    model = build_main_model(s)
    model.bind_tools([])  # نباید AttributeError بدهد


def test_openai_compatible_has_native_retries(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, main="openai-compatible:qwen")
    s.models.base_url = "http://localhost:11434/v1"
    s.models.utility = "openai-compatible:qwen"
    model = build_utility_model(s)
    main = model.runnable if hasattr(model, "runnable") else model
    assert isinstance(main, ChatOpenAI)
    assert main.max_retries == 2


def test_numes_prefix_uses_numes_url_and_key(tmp_path, monkeypatch):
    monkeypatch.setenv("NUMES_API_KEY", "sk-numes-test")
    s = _settings(tmp_path, monkeypatch, main="numes:z-ai/glm-5.3-flash:free")
    s.models.numes_base_url = "https://api.numes.ai/api/v1"
    model = build_main_model(s)
    main = model.runnable
    assert isinstance(main, ChatOpenAI)
    assert main.openai_api_base == "https://api.numes.ai/api/v1"
    assert main.model_name == "z-ai/glm-5.3-flash:free"


def test_1xai_prefix_uses_url_and_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    s = _settings(tmp_path, monkeypatch, main="1xai:gpt-6.3-astra")
    s.models.onexai_base_url = "https://1xai.ir/v1"
    model = build_main_model(s)
    main = model.runnable
    assert isinstance(main, ChatOpenAI)
    assert main.openai_api_base == "https://1xai.ir/v1"
    assert main.model_name == "gpt-6.3-astra"
    assert main.openai_api_key.get_secret_value() == "sk-1xai-test"


def test_1xai_requires_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ONEXAI_API_KEY", raising=False)
    s = _settings(tmp_path, monkeypatch, main="1xai:gpt-6.3-astra")
    with pytest.raises(ConfigError, match="1xai"):
        build_main_model(s)


def test_1xai_models_fail_fast_for_fallback_chain(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    s = _settings(tmp_path, monkeypatch, main="1xai:gpt-4o-mini")
    model = build_main_model(s)
    main = model.runnable if hasattr(model, "runnable") else model
    assert main.max_retries == 0


def test_utility_model_uses_configured_fallbacks(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    s = _settings(tmp_path, monkeypatch, main="1xai:gpt-4o-mini")
    s.models.utility = "1xai:qwen3.7-flash"
    s.models.fallbacks = ["1xai:gpt-6-luna"]
    model = build_utility_model(s)
    assert isinstance(model, RunnableWithFallbacks)
    assert model.runnable.model_name == "qwen3.7-flash"
    fallback_names = [f.model_name for f in model.fallbacks]
    assert fallback_names == ["gpt-4o-mini", "gpt-6-luna"]


def test_build_model_for_spec_falls_back_to_main(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEXAI_API_KEY", "sk-1xai-test")
    s = _settings(tmp_path, monkeypatch, main="1xai:gpt-4o-mini")
    s.models.fallbacks = ["1xai:gpt-6-luna"]
    model = build_model_for_spec(s, "1xai:qwen3.7-flash")
    assert isinstance(model, RunnableWithFallbacks)
    assert model.runnable.model_name == "qwen3.7-flash"
    assert [f.model_name for f in model.fallbacks] == ["gpt-4o-mini", "gpt-6-luna"]
