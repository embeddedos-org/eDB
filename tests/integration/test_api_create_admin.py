"""EDB_CREATE_ADMIN: the admin created at startup can log in through the API (eDB#383).

The startup rules are tested in tests/unit/test_unit_create_admin.py; this file
is here because it builds the app, which a unit test does not import.
"""

from fastapi.testclient import TestClient
from pydantic import SecretStr

from edb.api.app import create_app
from edb.config import EDBConfig

PASSWORD = "Start-Admin-Pw1"


def test_the_app_logs_the_configured_admin_in(tmp_path, monkeypatch):
    for name in ("EDB_CREATE_ADMIN", "EDB_ADMIN_USERNAME", "EDB_ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    config = EDBConfig(
        db_path=str(tmp_path / "edb.db"),
        jwt_secret="x" * 40,
        create_admin=True,
        admin_username="root",
        admin_password=SecretStr(PASSWORD),
    )
    with TestClient(create_app(config)) as client:
        resp = client.post("/auth/login", json={"username": "root", "password": PASSWORD})
    assert resp.status_code == 200
    assert resp.json()["access_token"]
