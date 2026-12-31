"""A page on another origin can read Retry-After on a 429."""

from fastapi.testclient import TestClient

from edb.api.app import create_app
from edb.config import EDBConfig


def test_a_page_on_another_origin_can_read_it():
    origin = "http://localhost:3000"
    config = EDBConfig(
        db_path=":memory:",
        jwt_secret="test-secret-key-minimum-32-bytes-ok!",
        cors_origins=origin,
        rate_limit_requests=1,
    )
    with TestClient(create_app(config)) as client:
        client.get("/health")
        limited = client.get("/health", headers={"Origin": origin})
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    assert limited.headers["access-control-expose-headers"] == "Retry-After"
