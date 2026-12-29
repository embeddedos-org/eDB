# SPDX-License-Identifier: MIT
"""Every edb command without --db uses EDB_DB_PATH, as edb serve does.

Only serve read EDB_DB_PATH (environment or .env); init, admin create, shell,
backup, restore and check defaulted to edb_data.db in the working directory,
so `edb admin create` with EDB_DB_PATH set created the admin in a database
the server never opens.
"""

import os
import sqlite3
import sys

import pytest

import edb.cli as cli_mod
from edb.core.database import Database


def run_cli(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli_mod.main()


@pytest.fixture
def workdir(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # .env and the edb_data.db default are relative to it
    monkeypatch.delenv("EDB_DB_PATH", raising=False)
    return tmp_path


def _tables(path):
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def test_init_uses_exported_db_path(monkeypatch, workdir, capsys):
    target = workdir / "app.db"
    monkeypatch.setenv("EDB_DB_PATH", str(target))
    run_cli(monkeypatch, ["init"])
    assert "_documents" in _tables(target)
    assert not (workdir / "edb_data.db").exists()
    assert str(target) in capsys.readouterr().out


def test_init_uses_db_path_from_dotenv(monkeypatch, workdir):
    (workdir / ".env").write_text("EDB_DB_PATH=from_dotenv.db\n", encoding="utf-8")
    run_cli(monkeypatch, ["init"])
    assert (workdir / "from_dotenv.db").exists()
    assert not (workdir / "edb_data.db").exists()


def test_admin_create_uses_exported_db_path(monkeypatch, workdir):
    target = workdir / "app.db"
    monkeypatch.setenv("EDB_DB_PATH", str(target))
    run_cli(monkeypatch, ["admin", "create", "--username", "boss", "--password", "Str0ng!Passw0rd"])
    conn = sqlite3.connect(target)
    try:
        names = [r[0] for r in conn.execute("SELECT username FROM _edb_users")]
    finally:
        conn.close()
    assert names == ["boss"]
    assert not (workdir / "edb_data.db").exists()


def test_backup_reads_exported_db_path(monkeypatch, workdir):
    source = workdir / "app.db"
    db = Database(str(source))
    db.kv.set("k", "v")
    db.close()
    monkeypatch.setenv("EDB_DB_PATH", str(source))
    dest = workdir / "copy.db"
    run_cli(monkeypatch, ["backup", "--dest", str(dest)])
    copy = Database(str(dest))
    try:
        assert copy.kv.get("k") == "v"
    finally:
        copy.close()


def test_flag_wins_over_exported_db_path(monkeypatch, workdir):
    monkeypatch.setenv("EDB_DB_PATH", str(workdir / "from_env.db"))
    run_cli(monkeypatch, ["init", "--db", str(workdir / "from_flag.db")])
    assert (workdir / "from_flag.db").exists()
    assert not (workdir / "from_env.db").exists()


def test_default_without_flag_env_or_dotenv(monkeypatch, workdir):
    run_cli(monkeypatch, ["init"])
    assert (workdir / "edb_data.db").exists()
    assert os.environ.get("EDB_DB_PATH") is None
