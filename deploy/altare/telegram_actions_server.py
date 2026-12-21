"""ورودی سرور MCP «telegram-actions» برای اجرا روی Altare (بدون نیاز به uv)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if not (SRC / "agenttg").is_dir():
    # در ریپو این فایل داخل deploy/altare است و src/ دو سطح بالاتر قرار دارد
    for parent in ROOT.parents:
        if (parent / "src" / "agenttg").is_dir():
            SRC = parent / "src"
            break
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agenttg.telegram_actions.server import main  # noqa: E402

if __name__ == "__main__":
    main()
