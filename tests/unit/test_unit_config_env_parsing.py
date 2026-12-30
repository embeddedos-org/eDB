# SPDX-License-Identifier: MIT
"""How EDBConfig reads EDB_* environment variables and .env.

Existing config tests cover EDB_CORS_ORIGINS, the eBot provider settings and
the admin settings. These cover type conversion of numbers and booleans from
environment text, refusal of text that is not one, the EDB_ prefix, which
source wins (argument over environment over .env), and the EDB_AUDIT_KEY
length rule at its boundary, counted in characters.
"""

import os
from typing import Any

import pytest
from pydantic import ValidationError

from edb.config import EDBConfig


# Explicit secrets, so no random secret is generated and logged.
def _config(**overrides: Any) -> EDBConfig:
    return EDBConfig(jwt_secret="j" * 40, encryption_key="e" * 40, **overrides)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    # No EDB_* variable from the shell, and no .env from the working directory.
    for name in list(os.environ):
        if name.upper().startswith("EDB_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def test_numbers_are_parsed_from_environment_text(monkeypatch):
    monkeypatch.setenv("EDB_API_PORT", "8081")
    monkeypatch.setenv("EDB_JWT_ACCESS_EXPIRE_MINUTES", "15")
    monkeypatch.setenv("EDB_RATE_LIMIT_REQUESTS", "250")
    config = _config()
    assert (config.api_port, config.jwt_access_expire_minutes, config.rate_limit_requests) == (
        8081,
        15,
        250,
    )


@pytest.mark.parametrize("raw", ["eighty", "80.5", "", "0x50"])
def test_a_number_setting_that_is_not_a_whole_number_is_refused(monkeypatch, raw):
    monkeypatch.setenv("EDB_API_PORT", raw)
    with pytest.raises(ValidationError, match="api_port"):
        _config()


@pytest.mark.parametrize("raw", ["false", "FALSE", "0", "no", "off", "f", "n"])
def test_false_spellings_turn_a_switch_off(monkeypatch, raw):
    monkeypatch.setenv("EDB_AUDIT_ENABLED", raw)
    monkeypatch.setenv("EDB_RATE_LIMIT_ENABLED", raw)
    config = _config()
    assert (config.audit_enabled, config.rate_limit_enabled) == (False, False)


@pytest.mark.parametrize("raw", ["true", "True", "1", "yes", "on"])
def test_true_spellings_turn_a_switch_on(monkeypatch, raw):
    monkeypatch.setenv("EDB_API_RELOAD", raw)
    assert _config().api_reload is True


@pytest.mark.parametrize("raw", ["maybe", "2", "disabled"])
def test_an_unknown_switch_value_is_refused_not_read_as_on(monkeypatch, raw):
    monkeypatch.setenv("EDB_AUDIT_ENABLED", raw)
    with pytest.raises(ValidationError, match="audit_enabled"):
        _config()


def test_variables_without_the_edb_prefix_are_ignored(monkeypatch):
    monkeypatch.setenv("API_PORT", "9999")
    monkeypatch.setenv("DB_PATH", "elsewhere.db")
    config = _config()
    assert (config.api_port, config.db_path) == (8000, "edb_data.db")


def test_a_constructor_argument_beats_the_environment(monkeypatch):
    monkeypatch.setenv("EDB_DB_PATH", "from_env.db")
    assert _config(db_path="from_arg.db").db_path == "from_arg.db"


def test_the_environment_beats_dotenv_and_dotenv_beats_the_default(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(
        "EDB_DB_PATH=from_dotenv.db\nEDB_API_HOST=0.0.0.0\n", encoding="utf-8"
    )
    monkeypatch.setenv("EDB_DB_PATH", "from_env.db")
    config = _config()
    assert (config.db_path, config.api_host) == ("from_env.db", "0.0.0.0")


def test_unicode_values_are_kept(monkeypatch, tmp_path):
    path = str(tmp_path / "données-表.db")
    monkeypatch.setenv("EDB_DB_PATH", path)
    assert _config().db_path == path


@pytest.mark.parametrize(
    ("key", "accepted"),
    [
        ("k" * 31, False),
        ("k" * 32, True),
        ("é" * 16, False),  # 32 UTF-8 bytes, but 16 characters
        ("é" * 32, True),
        ("", True),  # no key: the audit log is hashed without a secret
    ],
)
def test_audit_key_needs_32_characters(monkeypatch, key, accepted):
    monkeypatch.setenv("EDB_AUDIT_KEY", key)
    if accepted:
        assert _config().audit_key == key
    else:
        with pytest.raises(ValidationError, match="at least 32 characters"):
            _config()
