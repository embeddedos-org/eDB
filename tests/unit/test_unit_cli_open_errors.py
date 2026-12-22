"""A database that cannot be opened is one line and exit status 1."""

import sys

import pytest

import edb.cli as cli

COMMANDS = [
    ["init"],
    ["shell"],
    ["backup", "--dest", "copy.db"],
    ["admin", "create", "--username", "admin", "--password", "Admin@12345678!"],
]


@pytest.mark.parametrize("argv", COMMANDS, ids=lambda argv: argv[0])
def test_a_file_that_is_not_a_database(monkeypatch, tmp_path, capsys, argv):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "notes.txt"
    path.write_text("not a database, but long enough to be read as a header" * 40)
    before = path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["edb", *argv, "--db", str(path)])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert f"Could not open {path}: file is not a database" in capsys.readouterr().out
    assert path.read_bytes() == before
    assert not (tmp_path / "copy.db").exists()


def test_a_folder_that_cannot_be_created(monkeypatch, tmp_path, capsys):
    (tmp_path / "file").write_text("")
    path = tmp_path / "file" / "sub" / "x.db"
    monkeypatch.setattr(sys, "argv", ["edb", "init", "--db", str(path)])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert f"Could not open {path}: " in capsys.readouterr().out
