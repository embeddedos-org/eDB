# SPDX-License-Identifier: MIT
"""EDBConfig's fallback when EDB_JWT_SECRET or EDB_ENCRYPTION_KEY is not set.

_ensure_secrets() generates a random secret for each missing one and logs a
CRITICAL warning naming the variable. No existing test asserts that: what is
generated, that it differs per load, that a configured value is kept, that an
empty value counts as missing, which warnings are logged, and that the
generated encryption key works with EncryptionManager.
"""

import logging
import os
import re

import pytest

from edb.config import EDBConfig
from edb.security.encryption import EncryptionManager

JWT = "configured-jwt-secret-of-at-least-32-chars"
ENC = "configured-encryption-key-at-least-32-chars"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    # No EDB_* variable from the shell, and no .env from the working directory.
    for name in list(os.environ):
        if name.upper().startswith("EDB_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def _critical(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "edb.config" and r.levelno == logging.CRITICAL
    ]


def test_missing_secrets_are_generated_url_safe_and_long():
    config = EDBConfig()
    for value in (config.jwt_secret, config.encryption_key):
        # token_urlsafe(48): 48 random bytes, 64 URL-safe base64 characters.
        assert re.fullmatch(r"[A-Za-z0-9_-]{64}", value)
    assert config.jwt_secret != config.encryption_key


def test_each_load_generates_new_secrets():
    first, second = EDBConfig(), EDBConfig()
    assert first.jwt_secret != second.jwt_secret
    assert first.encryption_key != second.encryption_key


def test_configured_secrets_are_kept_and_nothing_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("EDB_JWT_SECRET", JWT)
    monkeypatch.setenv("EDB_ENCRYPTION_KEY", ENC)
    with caplog.at_level(logging.CRITICAL, logger="edb.config"):
        config = EDBConfig()
    assert (config.jwt_secret, config.encryption_key) == (JWT, ENC)
    assert _critical(caplog) == []


def test_both_missing_logs_one_warning_per_variable(caplog):
    with caplog.at_level(logging.CRITICAL, logger="edb.config"):
        EDBConfig()
    messages = _critical(caplog)
    assert len(messages) == 2
    assert "No EDB_JWT_SECRET configured" in messages[0]
    assert "No EDB_ENCRYPTION_KEY configured" in messages[1]


@pytest.mark.parametrize(
    ("set_name", "set_value", "missing"),
    [
        ("EDB_JWT_SECRET", JWT, "EDB_ENCRYPTION_KEY"),
        ("EDB_ENCRYPTION_KEY", ENC, "EDB_JWT_SECRET"),
    ],
)
def test_only_the_missing_secret_is_generated_and_named(
    monkeypatch, caplog, set_name, set_value, missing
):
    monkeypatch.setenv(set_name, set_value)
    with caplog.at_level(logging.CRITICAL, logger="edb.config"):
        config = EDBConfig()
    kept = config.jwt_secret if set_name == "EDB_JWT_SECRET" else config.encryption_key
    assert kept == set_value
    [message] = _critical(caplog)
    assert f"No {missing} configured" in message


def test_an_empty_value_counts_as_missing(monkeypatch, caplog):
    monkeypatch.setenv("EDB_JWT_SECRET", "")
    with caplog.at_level(logging.CRITICAL, logger="edb.config"):
        config = EDBConfig(encryption_key=ENC)
    assert len(config.jwt_secret) == 64
    [message] = _critical(caplog)
    assert "EDB_JWT_SECRET" in message


def test_the_warning_does_not_reveal_the_generated_secret(caplog):
    with caplog.at_level(logging.CRITICAL, logger="edb.config"):
        config = EDBConfig()
    logged = "\n".join(_critical(caplog))
    assert config.jwt_secret not in logged
    assert config.encryption_key not in logged


def test_generated_encryption_key_works_as_an_encryption_password():
    key = EDBConfig(jwt_secret=JWT).encryption_key
    token = EncryptionManager(key).encrypt("at rest")
    assert EncryptionManager(key).decrypt(token) == "at rest"
