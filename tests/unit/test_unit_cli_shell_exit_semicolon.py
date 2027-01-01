# SPDX-License-Identifier: MIT
"""edb shell leaves on "exit;" and "quit;", as on "exit" and "quit".

SQL users end each line with ";". "exit;" did not match the exit words, so
it was run as SQL ("near \\"exit\\": syntax error") and the shell kept prompting.
"""

import sys

import pytest

import edb.cli as cli_mod


def _run_shell(monkeypatch, db_path, lines):
    seen = []
    inputs = iter(lines)

    def fake_input(prompt=""):
        line = next(inputs)  # StopIteration here means the shell did not stop
        seen.append(line)
        return line

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(sys, "argv", ["edb", "shell", "--db", db_path])
    cli_mod.main()
    return seen


@pytest.mark.parametrize("word", ["exit;", "quit;", "EXIT;", "exit ;", "\\q;", "exit;;"])
def test_exit_word_with_semicolon_leaves(monkeypatch, tmp_db_path, capsys, word) -> None:
    seen = _run_shell(monkeypatch, tmp_db_path, [word, "SELECT 'still here'"])
    assert seen == [word]
    out = capsys.readouterr().out
    assert "syntax error" not in out
    assert "Bye!" in out


def test_exit_without_semicolon_still_leaves(monkeypatch, tmp_db_path, capsys) -> None:
    assert _run_shell(monkeypatch, tmp_db_path, ["exit", "SELECT 1"]) == ["exit"]
