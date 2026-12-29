"""Consistent SQLite backups + voice assets with retention (Windows-safe)."""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

KEEP = 7
DEFAULT_DB_NAMES = (
    "agenttg.db",
    "actions.db",
    "documents.db",
    "reminders.db",
    "credits.db",
    "user_settings.db",
    "voice_assets.db",
    "usage.db",
    "feedback.db",
    "image_assets.db",
    "payments.db",
    "support.db",
    "growth.db",
)


def backup_db(src: Path, dst: Path) -> None:
    source = sqlite3.connect(str(src))
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
        target.execute("PRAGMA integrity_check")
    finally:
        target.close()
        source.close()


def run_backup(
    root: Path,
    data_dir: Path,
    db_names: tuple[str, ...] | list[str] = DEFAULT_DB_NAMES,
    keep: int = KEEP,
) -> Path | None:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(root) / "backups" / stamp
    out.mkdir(parents=True, exist_ok=True)
    copied = 0
    for name in db_names:
        src = Path(data_dir) / name
        if not src.exists():
            continue
        backup_db(src, out / name)
        copied += 1
        print(f"backup: {name} -> {out / name}")
    assets = Path(data_dir) / "voice-assets"
    if assets.is_dir() and any(assets.iterdir()):
        shutil.copytree(assets, out / "voice-assets", dirs_exist_ok=True)
        copied += 1
        print(f"backup: voice-assets -> {out / 'voice-assets'}")
    if copied == 0:
        shutil.rmtree(out, ignore_errors=True)
        return None
    backups = sorted((p for p in (Path(root) / "backups").iterdir() if p.is_dir()), reverse=True)
    for old in backups[keep:]:
        shutil.rmtree(old, ignore_errors=True)
        print(f"removed old backup: {old.name}")
    print(f"done: {copied} item(s) -> {out}")
    return out
