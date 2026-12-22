"""edb backup says when it could not make a backup."""

import os
import sys

import pytest

import edb.cli as cli
from edb.core.database import Database


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "my.db"
    with Database(str(path)) as db:
        db.kv.set("k", "v")
    return path


def _backup(monkeypatch, capsys, source, dest):
    argv = ["edb", "backup", "--db", str(source), "--dest", str(dest)]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    out = capsys.readouterr().out
    assert "Backup created" not in out
    return out


@pytest.mark.parametrize("link", [False, True])
def test_the_database_itself(monkeypatch, tmp_path, capsys, source, link):
    dest = source
    if link:
        dest = tmp_path / "link.db"
        os.symlink(source, dest)
    assert "is the database itself" in _backup(monkeypatch, capsys, source, dest)
    with Database(str(source)) as db:
        assert db.kv.get("k") == "v"


def test_a_destination_that_cannot_be_written(monkeypatch, tmp_path, capsys, source):
    text = tmp_path / "notes.txt"
    text.write_text("not a database" * 100)
    for dest in (tmp_path / "missing" / "b.db", tmp_path, text):
        assert "Could not write the backup" in _backup(monkeypatch, capsys, source, dest)
    assert text.read_text() == "not a database" * 100
