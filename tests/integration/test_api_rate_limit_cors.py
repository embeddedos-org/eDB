"""The rate limiter and CORS together: a 429 must carry CORS headers, and
browser preflight requests must not count against the limit."""

import pytest
from fastapi.testclient import TestClient

from edb.api.app import create_app
from edb.config import EDBConfig

ORIGIN = "http://localhost:3000"


@pytest.fixture
def client(tmp_path):
    config = EDBConfig(
        db_path=str(tmp_path / "edb.db"),
        jwt_secret="test-secret-key-minimum-32-bytes-ok!",
        cors_origins=ORIGIN,
        rate_limit_requests=2,
        rate_limit_window_seconds=60,
    )
    with TestClient(create_app(config)) as client:
        yield client


def test_rate_limited_response_carries_cors_headers(client):
    statuses = [client.get("/health", headers={"Origin": ORIGIN}) for _ in range(3)]
    assert [r.status_code for r in statuses] == [200, 200, 429]
    # Without the header a browser reports a CORS error instead of the 429.
    assert statuses[2].headers["access-control-allow-origin"] == ORIGIN


def test_preflight_requests_do_not_count_against_the_limit(client):
    preflight = {
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization",
    }
    for _ in range(5):
        assert client.options("/health", headers=preflight).status_code == 200
    statuses = [client.get("/health", headers={"Origin": ORIGIN}).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
