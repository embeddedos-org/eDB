"""Numeric settings outside their range are refused when the settings load."""

from typing import Any

import pytest
from pydantic import ValidationError

from edb.config import EDBConfig

SECRETS: dict[str, Any] = {"jwt_secret": "x" * 32, "encryption_key": "y"}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("api_port", 65536),
        ("api_port", -1),
        ("jwt_access_expire_minutes", 0),
        ("jwt_refresh_expire_days", -1),
        ("rate_limit_requests", 0),
        ("rate_limit_window_seconds", 0),
    ],
)
def test_out_of_range(monkeypatch, name, value):
    monkeypatch.setenv(f"EDB_{name.upper()}", str(value))
    with pytest.raises(ValidationError, match=name):
        EDBConfig(**SECRETS)


def test_the_ends_of_the_ranges():
    config = EDBConfig(
        **SECRETS,
        api_port=0,
        jwt_access_expire_minutes=1,
        jwt_refresh_expire_days=1,
        rate_limit_requests=1,
        rate_limit_window_seconds=1,
    )
    assert config.api_port == 0
    assert EDBConfig(**SECRETS, api_port=65535).api_port == 65535
