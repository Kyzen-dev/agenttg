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
    source = sqlite3.connect(str(src), timeout=10)
    target = sqlite3.connect(str(dst), timeout=10)
    try:
        source.backup(target)
        row = target.execute("PRAGMA integrity_check").fetchone()
        result = str(row[0]) if row else ""
        if result.lower() != "ok":
            raise RuntimeError(f"backup integrity check failed for {src.name}: {result}")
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
    backups_root = Path(root) / "backups"
    out = backups_root / stamp
    suffix = 1
    while out.exists():
        out = backups_root / f"{stamp}-{suffix}"
        suffix += 1
    out.mkdir(parents=True, exist_ok=False)
    copied = 0
    try:
        for name in db_names:
            src = Path(data_dir) / name
            if not src.exists():
                continue
            backup_db(src, out / name)
            copied += 1
            print(f"backup: {name} -> {out / name}")
        for folder_name in ("voice-assets", "images"):
            assets = Path(data_dir) / folder_name
            if assets.is_dir() and any(assets.iterdir()):
                shutil.copytree(assets, out / folder_name, dirs_exist_ok=True)
                copied += 1
                print(f"backup: {folder_name} -> {out / folder_name}")
        if copied == 0:
            shutil.rmtree(out, ignore_errors=True)
            return None
    except Exception:
        shutil.rmtree(out, ignore_errors=True)
        raise
    backups = sorted((p for p in (Path(root) / "backups").iterdir() if p.is_dir()), reverse=True)
    for old in backups[keep:]:
        shutil.rmtree(old, ignore_errors=True)
        print(f"removed old backup: {old.name}")
    print(f"done: {copied} item(s) -> {out}")
    return out
