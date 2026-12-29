"""Backup completeness: all databases and voice assets, with nested retention cleanup."""
import sqlite3

from agenttg.backup import DEFAULT_DB_NAMES, run_backup


def _make_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('ok')")
    conn.commit()
    conn.close()


def test_default_db_names_include_new_databases():
    assert "usage.db" in DEFAULT_DB_NAMES
    assert "voice_assets.db" in DEFAULT_DB_NAMES
    assert "payments.db" in DEFAULT_DB_NAMES
    assert "support.db" in DEFAULT_DB_NAMES
    assert "growth.db" in DEFAULT_DB_NAMES


def test_run_backup_copies_all_databases_and_voice_assets(tmp_path):
    data = tmp_path / "data"
    names = ("agenttg.db", "usage.db", "voice_assets.db", "payments.db", "support.db", "growth.db")
    for name in names:
        _make_db(data / name)
    assets = data / "voice-assets"
    assets.mkdir(parents=True)
    (assets / "a.wav").write_bytes(b"RIFFDATA")

    out = run_backup(
        tmp_path,
        data,
        db_names=names,
        keep=3,
    )
    assert out is not None
    for name in names:
        assert (out / name).exists()
    assert (out / "voice-assets" / "a.wav").read_bytes() == b"RIFFDATA"
    conn = sqlite3.connect(str(out / "usage.db"))
    try:
        assert conn.execute("SELECT x FROM t").fetchone()[0] == "ok"
    finally:
        conn.close()


def test_run_backup_retention_removes_nested_old_backups(tmp_path):
    data = tmp_path / "data"
    _make_db(data / "agenttg.db")
    old_nested = tmp_path / "backups" / "20000101-000000" / "voice-assets"
    old_nested.mkdir(parents=True)
    (old_nested / "old.wav").write_bytes(b"OLD")
    old2 = tmp_path / "backups" / "20000102-000000"
    old2.mkdir(parents=True)
    (old2 / "x.db").write_bytes(b"x")

    out = run_backup(tmp_path, data, db_names=("agenttg.db",), keep=1)
    assert out is not None
    dirs = [p.name for p in (tmp_path / "backups").iterdir() if p.is_dir()]
    assert dirs == [out.name]


def test_run_backup_nothing_to_backup(tmp_path):
    assert run_backup(tmp_path, tmp_path / "data", db_names=("agenttg.db",)) is None
    backups_dir = tmp_path / "backups"
    if backups_dir.exists():
        assert list(backups_dir.iterdir()) == []
