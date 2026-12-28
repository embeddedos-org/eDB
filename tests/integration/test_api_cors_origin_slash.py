"""A trailing slash in EDB_CORS_ORIGINS does not block the origin."""

from fastapi.testclient import TestClient

from edb.api.app import create_app
from edb.config import EDBConfig


def test_a_trailing_slash_is_ignored(tmp_path):
    config = EDBConfig(
        db_path=str(tmp_path / "x.db"),
        jwt_secret="s" * 40,
        encryption_key="k" * 40,
        cors_origins="http://localhost:3000/, https://a.example",
    )
    with TestClient(create_app(config)) as client:
        for origin in ("http://localhost:3000", "https://a.example"):
            headers = client.get("/health", headers={"Origin": origin}).headers
            assert headers["access-control-allow-origin"] == origin
        other = client.get("/health", headers={"Origin": "http://localhost:3001"})
        assert "access-control-allow-origin" not in other.headers
