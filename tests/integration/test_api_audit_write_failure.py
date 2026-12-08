"""A change that is made is answered as made, even if its audit entry cannot be
written (eDB#367).

Each route commits its change, then writes the audit entry. A failed audit write
(the database locked past the busy timeout, or full) turned the finished change
into a 500 (a 400 for POST /sql/execute), and a client that retried made the
change twice. The failure is now logged at ERROR, and the response is the one
for the change.
"""

import logging
import sqlite3

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def audit_down(app_client, h, monkeypatch):
    """From here on, every audit write fails as a locked database does."""
    calls = []

    def locked(**entry):
        calls.append(entry["action"])
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(app_client.app.state.edb.audit, "log", locked)
    return calls


def test_kv_set_and_delete(app_client, h, audit_down, caplog):
    with caplog.at_level(logging.ERROR, logger="edb.api"):
        resp = app_client.put("/kv/greeting", json={"value": "hi"}, headers=h)
    assert resp.status_code == 200, resp.text
    assert app_client.get("/kv/greeting", headers=h).json()["value"] == "hi"
    assert "Audit entry not written" in caplog.text
    assert "'kv_set'" in caplog.text

    resp = app_client.delete("/kv/greeting", headers=h)
    assert resp.status_code == 200, resp.text
    assert app_client.get("/kv/greeting", headers=h).status_code == 404
    assert audit_down == ["kv_set", "kv_delete"]


def test_document_insert_update_delete(app_client, h, audit_down):
    resp = app_client.post("/docs/notes", json={"data": {"n": 1}, "doc_id": "d1"}, headers=h)
    assert resp.status_code == 201, resp.text
    resp = app_client.put("/docs/notes/d1", json={"data": {"n": 2}}, headers=h)
    assert resp.status_code == 200, resp.text
    assert app_client.get("/docs/notes/d1", headers=h).json()["data"] == {"n": 2}
    assert app_client.delete("/docs/notes/d1", headers=h).status_code == 200
    assert audit_down == ["doc_insert", "doc_update", "doc_delete"]


def test_raw_sql(app_client, h, audit_down):
    # It answered 400 "database is locked": the route's except caught the audit error.
    resp = app_client.post("/sql/execute", json={"sql": "CREATE TABLE t (id INTEGER)"}, headers=h)
    assert resp.status_code == 200, resp.text
    assert "t" in app_client.app.state.edb.database.sql.list_tables()
    assert audit_down == ["sql_execute"]


def test_register_and_admin_role_change(app_client, h, audit_down):
    resp = app_client.post(
        "/auth/register", json={"username": "bob", "password": "Bob@1234567890!"}
    )
    assert resp.status_code == 201, resp.text
    bob = resp.json()["id"]
    resp = app_client.put(f"/admin/users/{bob}/role", json={"role": "read_write"}, headers=h)
    assert resp.status_code == 200, resp.text
    assert app_client.app.state.edb.user_manager.get_by_id(bob).role.value == "read_write"
    assert audit_down == ["user_registered", "role_updated"]


def test_login(app_client, audit_down):
    resp = app_client.post("/auth/login", json={"username": "admin", "password": "Admin@12345678!"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_token"]
    assert audit_down == ["login_success"]


def test_a_refusal_is_still_a_refusal(app_client, h, audit_down):
    resp = app_client.post("/sql/execute", json={"sql": "SELECT * FROM _edb_users"}, headers=h)
    assert resp.status_code == 403
    assert audit_down == ["sql_execute_refused"]
