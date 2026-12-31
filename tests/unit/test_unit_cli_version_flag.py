"""edb --version prints what edb version prints."""

import sys

from edb import __version__, cli


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli.main()


def test_the_flag_and_the_command_agree(monkeypatch, capsys):
    run_cli(monkeypatch, "--version")
    flag = capsys.readouterr().out
    run_cli(monkeypatch, "version")
    assert flag == capsys.readouterr().out == f"eDB v{__version__}\n"
