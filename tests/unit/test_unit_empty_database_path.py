"""An empty database path is refused; it opened a temporary database."""

import sys

import pytest

import edb.cli as cli
from edb.core.database import Database


def test_library():
    with pytest.raises(ValueError, match="path must not be empty"):
        Database("")


@pytest.mark.parametrize(
    "argv",
    [
        ["init"],
        ["shell"],
        ["serve"],
        ["check"],
        ["backup", "--dest", "x"],
        ["restore", "--source", "x"],
        ["admin", "create", "--username", "u"],
    ],
)
def test_cli(monkeypatch, capsys, argv):
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: None)
    monkeypatch.setattr("builtins.input", lambda prompt: "exit")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "x")
    monkeypatch.setattr(sys, "argv", ["edb", *argv, "--db", ""])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    assert "the path must not be empty" in capsys.readouterr().err
