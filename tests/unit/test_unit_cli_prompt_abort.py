"""An aborted password prompt is not a traceback."""

import sys

import pytest

from edb import cli


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli.main()


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_the_command_ends_with_a_message(monkeypatch, tmp_path, capsys, error):
    def aborted(prompt):
        raise error

    monkeypatch.setattr(cli.getpass, "getpass", aborted)
    path = tmp_path / "a.db"
    with pytest.raises(SystemExit) as exit_info:
        run_cli(monkeypatch, "admin", "create", "--username", "bob", "--db", str(path))
    assert exit_info.value.code == 1
    assert "no admin was created" in capsys.readouterr().out
    assert not path.exists()
