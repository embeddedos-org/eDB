"""A short EDB_JWT_SECRET is reported at startup, and not refused."""

import logging

import pytest

from edb.config import EDBConfig


@pytest.mark.parametrize(
    ("secret", "warned"), [("s" * 31, True), ("s" * 32, False), ("é" * 16, False), ("", False)]
)
def test_a_short_secret_is_reported(tmp_path, monkeypatch, caplog, secret, warned):
    monkeypatch.chdir(tmp_path)
    with caplog.at_level(logging.WARNING, logger="edb.config"):
        config = EDBConfig(jwt_secret=secret, encryption_key="k")
    assert ("EDB_JWT_SECRET is shorter than 32 bytes" in caplog.text) is warned
    assert not secret or config.jwt_secret == secret
    assert not secret or secret not in caplog.text
