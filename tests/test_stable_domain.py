from pathlib import Path

from agenttg.config import load_settings
from agenttg.main import load_env_file


def test_stable_domain_in_config(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "t")
    env = tmp_path / ".env"
    env.write_text("BOT_TOKEN=t\n", encoding="utf-8")
    load_env_file(env)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "bot:\n  token: ${BOT_TOKEN}\nmodels:\n  main: x\n  utility: y\n"
        "webapp:\n  public_url: https://faramarzky.loc.cc\n",
        encoding="utf-8",
    )
    s = load_settings(cfg)
    assert s.webapp.public_url == "https://faramarzky.loc.cc"


def test_watchdog_does_not_overwrite_stable_domain():
    text = Path("scripts/watchdog.ps1").read_text(encoding="utf-8")
    assert "faramarzky\\.loc\\.cc' -Quiet" in text
    assert "trycloudflare" in text
    assert "update_miniapp_url.py" in text
