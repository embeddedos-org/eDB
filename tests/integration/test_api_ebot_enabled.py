"""EDB_EBOT_ENABLED=false turns off POST /ebot/query (eDB#383)."""

import os
import tempfile
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from edb.api.app import create_app
from edb.api.dependencies import AppState
from edb.config import EDBConfig


@pytest.fixture
def make_client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Generator:
    # EDBConfig reads the environment and ./.env: start each test from neither
    # (an empty working directory has no .env), so an EDB_EBOT_ENABLED set on
    # the machine cannot decide the result.
    monkeypatch.delenv("EDB_EBOT_ENABLED", raising=False)
    monkeypatch.chdir(tmp_path)
    made: list[tuple[AppState, str]] = []

    def make(**settings) -> TestClient:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            path = f.name
        config = EDBConfig(
            db_path=path,
            jwt_secret="test-secret-key-minimum-32-bytes-ok!",
            **settings,
        )
        app = create_app(config)
        state = AppState(config)
        state.user_manager.ensure_admin_exists(username="admin", password="Admin@12345678!")
        app.state.edb = state
        made.append((state, path))
        return TestClient(app)

    yield make
    for state, path in made:
        state.database.close()
        if os.path.exists(path):
            os.unlink(path)


def _token(client: TestClient) -> str:
    resp = client.post("/auth/login", json={"username": "admin", "password": "Admin@12345678!"})
    token: str = resp.json()["access_token"]
    return token


def test_a_disabled_ebot_answers_404(make_client):
    # It answered 200 and ran the query: the setting was never read.
    client = make_client(ebot_enabled=False)
    headers = {"Authorization": f"Bearer {_token(client)}"}
    resp = client.post("/ebot/query", json={"text": "list tables"}, headers=headers)
    assert resp.status_code == 404


def test_a_disabled_ebot_is_not_in_the_openapi_schema(make_client):
    client = make_client(ebot_enabled=False)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/ebot/query" not in paths
    assert "/sql/tables" in paths


def test_ebot_is_on_by_default(make_client):
    client = make_client()
    headers = {"Authorization": f"Bearer {_token(client)}"}
    resp = client.post("/ebot/query", json={"text": "list tables"}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert "/ebot/query" in client.get("/openapi.json").json()["paths"]


def test_the_environment_variable_turns_ebot_off(make_client, monkeypatch):
    monkeypatch.setenv("EDB_EBOT_ENABLED", "false")
    client = make_client()
    headers = {"Authorization": f"Bearer {_token(client)}"}
    resp = client.post("/ebot/query", json={"text": "list tables"}, headers=headers)
    assert resp.status_code == 404
