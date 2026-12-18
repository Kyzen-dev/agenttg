"""CLI wrapper: full backup of SQLite databases and voice assets."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agenttg.backup import DEFAULT_DB_NAMES, run_backup  # noqa: E402
from agenttg.config import load_env_file, load_settings  # noqa: E402


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    load_env_file(root / ".env")
    settings = load_settings(root / "config.yaml")
    data_dir = Path(settings.db.sqlite_path).parent
    if not data_dir.is_absolute():
        data_dir = root / data_dir
    primary = Path(settings.db.sqlite_path).name
    names = [primary, *[name for name in DEFAULT_DB_NAMES if name != primary]]
    out = run_backup(root, data_dir, names)
    if out is None:
        print("nothing to back up")


if __name__ == "__main__":
    main()
