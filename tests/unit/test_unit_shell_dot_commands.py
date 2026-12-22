"""edb shell answers its dot commands itself."""

import sys

import edb.cli as cli


def _shell(monkeypatch, capsys, path, *lines):
    answers = iter([*lines, "exit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(sys, "argv", ["edb", "shell", "--db", path])
    cli.main()
    return capsys.readouterr().out


def test_help_names_every_command(monkeypatch, tmp_db_path, capsys):
    out = _shell(monkeypatch, capsys, tmp_db_path, ".help")
    for command in (".tables", ".collections", ".graph", ".help", "exit"):
        assert f"\n  {command} " in out


def test_an_unknown_command_is_not_run_as_sql(monkeypatch, tmp_db_path, capsys):
    out = _shell(monkeypatch, capsys, tmp_db_path, ".schema t")
    assert "Unknown command: .schema t. Type .help for the list." in out
    assert "syntax error" not in out


def test_case_is_ignored_and_sql_still_runs(monkeypatch, tmp_db_path, capsys):
    out = _shell(monkeypatch, capsys, tmp_db_path, "CREATE TABLE T1 (a)", ".TABLES", "SELECT .5")
    assert "\n  T1\n" in out
    assert "(1 rows)" in out
