"""A locked database is the server's fault: a 500, not a 400."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from edb.core import engine
from edb.core.engine import is_database_fault

COLUMN = {"name": "a", "col_type": "INTEGER"}


@pytest.fixture
def locked(app_client, admin_token, monkeypatch):
    """A client whose database another connection holds the write lock of."""
    h = {"Authorization": f"Bearer {admin_token}"}
    app_client.post("/sql/tables", json={"name": "t", "columns": [COLUMN]}, headers=h)
    database = app_client.app.state.edb.database
    database.engine.close()  # so each thread connects again, with the short timeout
    monkeypatch.setattr(engine, "_BUSY_TIMEOUT", 0.05)
    other = sqlite3.connect(database.engine._path)
    other.execute("BEGIN IMMEDIATE")
    client = TestClient(app_client.app, raise_server_exceptions=False, headers=h)
    # The audit log is on the same database; its failure is not what is tested.
    monkeypatch.setattr(app_client.app.state.edb.audit, "log", lambda **entry: 0)
    yield client
    other.close()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/sql/tables/t/insert", {"data": {"a": 1}}),
        ("PUT", "/sql/tables/t/update", {"data": {"a": 1}, "where": {"a": 2}}),
        ("POST", "/sql/tables", {"name": "u", "columns": [COLUMN]}),
        ("POST", "/sql/execute", {"sql": "INSERT INTO t VALUES (1)"}),
        ("POST", "/ebot/query", {"text": "insert a=1 into t"}),
        ("PUT", "/kv/k", {"value": 1}),
    ],
)
def test_a_write_is_a_500(locked, method, path, body):
    assert locked.request(method, path, json=body).status_code == 500


def test_a_bad_request_is_still_a_400(app_client, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    for path, body in (
        ("/sql/tables/nosuch/insert", {"data": {"a": 1}}),
        ("/sql/execute", {"sql": "SELEC 1"}),
        ("/ebot/query", {"text": "show all nosuch"}),
    ):
        assert app_client.post(path, json=body, headers=h).status_code == 400


@pytest.mark.parametrize(
    ("code", "fault"),
    [
        (sqlite3.SQLITE_BUSY, True),
        (sqlite3.SQLITE_IOERR | 3 << 8, True),  # an extended code
        (sqlite3.SQLITE_FULL, True),
        (sqlite3.SQLITE_ERROR, False),
        (sqlite3.SQLITE_CONSTRAINT, False),
        (None, False),
    ],
)
def test_codes(code, fault):
    error = sqlite3.OperationalError("x")
    if code is not None:
        error.sqlite_errorcode = code
    assert is_database_fault(error) is fault
