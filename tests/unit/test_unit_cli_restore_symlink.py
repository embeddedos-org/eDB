"""edb restore replaces the database a symlink points to, not the link."""

import sys

import pytest

from edb import cli
from edb.core.database import Database


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli.main()


def test_the_real_database_is_restored(monkeypatch, tmp_path):
    real = tmp_path / "data" / "real.db"
    link = tmp_path / "app.db"
    backup = str(tmp_path / "backup.db")
    for path, value in ((str(real), "old"), (backup, "restored")):
        with Database(path) as db:
            db.kv.set("k", value)
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlinks need a privilege here")
    stale = tmp_path / "data" / "real.db-shm"
    stale.write_bytes(b"left by the old database")

    run_cli(monkeypatch, "restore", "--source", backup, "--db", str(link))

    assert link.is_symlink()
    assert not stale.exists()
    with Database(str(real)) as db:
        assert db.kv.get("k") == "restored"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app.db", "backup.db", "data"]
