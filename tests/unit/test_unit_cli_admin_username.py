"""edb admin create states the username rule in one line."""

import sys

import pytest

import edb.cli as cli


@pytest.mark.parametrize("username", ["ab", "x" * 51])
def test_a_username_of_the_wrong_length(monkeypatch, tmp_path, capsys, username):
    def no_prompt(prompt):
        raise AssertionError("asked for a password")

    monkeypatch.setattr("getpass.getpass", no_prompt)
    db = tmp_path / "my.db"
    argv = ["edb", "admin", "create", "--username", username, "--db", str(db)]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert capsys.readouterr().out == "❌ Username must be 3 to 50 characters.\n"
    assert not db.exists()
