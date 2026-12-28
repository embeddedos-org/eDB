"""X-Process-Time does not depend on the rate limiter."""

import pytest
from fastapi.testclient import TestClient

from edb.api.app import create_app
from edb.config import EDBConfig


@pytest.mark.parametrize("rate_limit", [True, False])
def test_the_header_is_sent(tmp_path, rate_limit):
    config = EDBConfig(
        db_path=str(tmp_path / "x.db"),
        jwt_secret="s" * 40,
        encryption_key="k" * 40,
        rate_limit_enabled=rate_limit,
    )
    with TestClient(create_app(config)) as client:
        assert float(client.get("/health").headers["X-Process-Time"]) >= 0
