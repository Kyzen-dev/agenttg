from pathlib import Path


def test_watchdog_has_self_healing_steps():
    text = Path("scripts/watchdog.ps1").read_text(encoding="utf-8")
    assert "Start-Sleep -Seconds 60" in text
    assert "agenttg.main" in text
    assert "server.py" in text
    assert "cloudflared" in text
    assert "trycloudflare.com" in text
    assert "update_miniapp_url.py" in text
    assert "Invoke-RestMethod" in text or "Invoke-WebRequest" in text


def test_launcher_runs_watchdog():
    text = Path("start-all.bat").read_text(encoding="utf-8")
    assert "watchdog.ps1" in text
