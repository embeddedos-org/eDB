"""edb serve names the setting that is wrong, without a traceback."""

import sys

import pytest

from edb import cli


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli.main()


@pytest.fixture(autouse=True)
def elsewhere(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("EDB_API_PORT", "abc", "EDB_API_PORT: Input should be a valid integer"),
        ("EDB_AUDIT_KEY", "hush", "at least 32 characters"),
        ("EDB_EBOT_PROVIDER", "other", "must be one of rule_based, openai"),
    ],
)
def test_the_setting_is_named(monkeypatch, capsys, variable, value, message):
    monkeypatch.setenv(variable, value)
    with pytest.raises(SystemExit) as exit_info:
        run_cli(monkeypatch, "serve")
    out = capsys.readouterr().out
    assert exit_info.value.code == 1
    assert out.startswith(f"❌ {variable}: ") and message in out
    assert "hush" not in out


def test_settings_that_conflict_have_no_field(monkeypatch, capsys):
    monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, "serve")
    assert capsys.readouterr().out.startswith("❌ EDB_EBOT_PROVIDER=openai needs")
