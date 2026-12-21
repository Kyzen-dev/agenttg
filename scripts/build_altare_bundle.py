"""Build a lean zip bundle of AgentTg for Altare Bot Hosting (Python template).

Usage:
    uv run python scripts/build_altare_bundle.py
Output:
    dist/agenttg-altare.zip
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy" / "altare"
OUT = ROOT / "dist" / "agenttg-altare.zip"
OUT_WITH_ENV = ROOT / "dist" / "agenttg-altare-with-env.zip"

# (source path, archive path)
ROOT_FILES = [
    (DEPLOY / "bot.py", "bot.py"),
    (DEPLOY / "telegram_actions_server.py", "telegram_actions_server.py"),
    (DEPLOY / "requirements.txt", "requirements.txt"),
    (DEPLOY / "config.yaml", "config.yaml"),
    (DEPLOY / ".env.example", ".env.example"),
]
TREES = ["src", "presets"]
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", "node_modules", ".venv", "venv"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def _iter_tree(base: Path):
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        yield path, Path(base.name) / rel


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--with-env", action="store_true",
        help="also write a variant containing your local .env "
             "(SECRET: share/upload carefully, delete after upload)",
    )
    args = parser.parse_args()

    missing = [str(src) for src, _ in ROOT_FILES if not src.exists()]
    if missing:
        print("Missing bundle files:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for src, arc in ROOT_FILES:
            zf.write(src, arc)
            count += 1
        for tree in TREES:
            base = ROOT / tree
            if not base.is_dir():
                continue
            for path, rel in _iter_tree(base):
                zf.write(path, rel.as_posix())
                count += 1

    size_mb = OUT.stat().st_size / (1024 * 1024)
    print(f"Built {OUT} ({count} files, {size_mb:.2f} MB)")
    print("Upload it to the Altare server root and extract, then create .env (see .env.example).")

    if args.with_env:
        env_file = ROOT / ".env"
        if not env_file.exists():
            print("Skipping --with-env: .env not found", file=sys.stderr)
            return 1
        OUT_WITH_ENV.write_bytes(OUT.read_bytes())
        with zipfile.ZipFile(OUT_WITH_ENV, "a", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            zf.write(env_file, ".env")
        print(f"Built {OUT_WITH_ENV} (contains .env; keep it private)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
