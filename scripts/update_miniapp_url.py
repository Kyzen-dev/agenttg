"""Update Mini App public URL in config.yaml and Telegram menu (after quick-tunnel restart)."""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

from agenttg.config import load_settings
from agenttg.main import load_env_file


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: uv run python scripts/update_miniapp_url.py https://xxxx.trycloudflare.com")
    url = sys.argv[1].strip().rstrip("/")
    if not url.startswith("https://"):
        raise SystemExit("URL must start with https://")
    load_env_file()
    path = Path("config.yaml")
    settings = load_settings(path)
    text = path.read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        if line.strip().startswith("public_url:"):
            lines.append(f"  public_url: {url}")
        else:
            lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    response = httpx.post(
        f"https://api.telegram.org/bot{settings.bot.token}/setChatMenuButton",
        json={"menu_button": {"type": "web_app", "text": "🎛 پنل", "web_app": {"url": url}}},
        timeout=30,
    )
    response.raise_for_status()
    print(f"Mini App URL updated: {url}")
    print(response.text)


if __name__ == "__main__":
    main()
