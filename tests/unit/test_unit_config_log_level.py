"""EDB_LOG_LEVEL is a level's name, or startup stops."""

from typing import Any

import pytest
from pydantic import ValidationError

from edb.config import EDBConfig

SECRETS: dict[str, Any] = {"jwt_secret": "x" * 32, "encryption_key": "y"}


@pytest.mark.parametrize("level", ["WARNIGN", "trace", "basic_format", ""])
def test_unknown(monkeypatch, level):
    monkeypatch.setenv("EDB_LOG_LEVEL", level)
    with pytest.raises(ValidationError, match="must be one of DEBUG"):
        EDBConfig(**SECRETS)


@pytest.mark.parametrize("level", ["debug", "INFO", " Warning ", "ERROR", "critical"])
def test_known(level):
    assert EDBConfig(**SECRETS, log_level=level).log_level == level.strip().upper()
