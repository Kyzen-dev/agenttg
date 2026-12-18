"""Shared fixtures: typed Settings built from a temp YAML (no network)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agenttg.config import load_settings

BASE_YAML = """\
bot:
  token: ${BOT_TOKEN}
  admin_ids: [111]
  allowed_user_ids: [111, 222]
  polling: true
models:
  main: openai:gpt-4o-mini
  utility: openai:gpt-4o-mini
  fallbacks:
    - anthropic:claude-haiku-4-5
  base_url: null
persona:
  name: دستیار
  tone: صمیمی و دقیق
db:
  sqlite_path: data/agenttg.db
voice:
  cilla_base_url: http://127.0.0.1:8000
  mode: "off"
  model: lite
  voice: parisa.wav
tools:
  tavily_api_key: null
  image_enabled: true
"""


def make_yaml_with(token_value: str, tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(BASE_YAML.replace("${BOT_TOKEN}", token_value), encoding="utf-8")
    return cfg


@pytest.fixture
def config_path(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("BOT_TOKEN", "123:ABC")
    return make_yaml_with("${BOT_TOKEN}", tmp_path)


@pytest.fixture
def settings(config_path):
    return load_settings(config_path)
