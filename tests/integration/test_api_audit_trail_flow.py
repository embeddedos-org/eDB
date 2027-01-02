"""The audit trail a sequence of requests leaves, read back through GET /admin/audit.

test_api_audit_write_failure.py checks which action each route tries to log,
with the audit write made to fail. Nothing read the entries back over HTTP to
check who they name and what they say: a route that logged the admin's id
instead of the caller's, dropped the key or document id from ``details``, or
logged a request that changed nothing (refused, or for a missing key), passed.
These tests drive a whole session (register, promote, log in, write, read,
delete) and check the entries it leaves, the event_type filter and paging.
"""

from typing import Any

import pytest

PASSWORD = "Bob@1234567890!"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def h(admin_token: str) -> dict[str, str]:
    return _auth(admin_token)


@pytest.fixture
def admin_id(app_client: Any, h: dict[str, str]) -> str:
    return str(app_client.get("/auth/me", headers=h).json()["id"])


def _logs(client: Any, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    resp = client.get("/admin/audit", params={"limit": 1000, **params}, headers=h)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == len(body["logs"])
    return list(body["logs"])


def _actions(logs: list[dict[str, Any]], wanted: set[str]) -> list[str]:
    return [e["action"] for e in logs if e["action"] in wanted]


def _register_and_login(client: Any, username: str) -> tuple[str, dict[str, str]]:
    resp = client.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    user_id = resp.json()["id"]
    resp = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return user_id, _auth(resp.json()["access_token"])


def test_a_whole_session_is_logged_under_the_acting_user(app_client, h, admin_id):
    bob, bh = _register_and_login(app_client, "bob")
    resp = app_client.put(f"/admin/users/{bob}/role", json={"role": "read_write"}, headers=h)
    assert resp.status_code == 200, resp.text

    assert app_client.put("/kv/colour", json={"value": "blue"}, headers=bh).status_code == 200
    resp = app_client.post("/docs/notes", json={"data": {"n": 1}, "doc_id": "d1"}, headers=bh)
    assert resp.status_code == 201
    assert app_client.put("/docs/notes/d1", json={"data": {"n": 2}}, headers=bh).status_code == 200
    assert app_client.get("/docs/notes/d1", headers=bh).json()["data"] == {"n": 2}
    assert app_client.delete("/docs/notes/d1", headers=bh).status_code == 200
    assert app_client.delete("/kv/colour", headers=bh).status_code == 200

    logs = _logs(app_client, h)
    by_action = {e["action"]: e for e in logs}

    registered = by_action["user_registered"]
    assert (registered["user_id"], registered["username"]) == (bob, "bob")
    assert registered["event_type"] == "auth"

    role = by_action["role_updated"]
    assert role["user_id"] == admin_id
    assert role["event_type"] == "admin"
    assert role["details"] == {"target_user": bob, "new_role": "read_write"}

    writes = ["kv_set", "doc_insert", "doc_update", "doc_delete", "kv_delete"]
    # Newest first.
    assert _actions(logs, set(writes)) == list(reversed(writes))
    for action in writes:
        assert by_action[action]["user_id"] == bob, action
        assert by_action[action]["event_type"] == "query", action
    assert by_action["kv_set"]["details"] == {"key": "colour"}
    assert by_action["kv_delete"]["details"] == {"key": "colour"}
    for action in ("doc_insert", "doc_update", "doc_delete"):
        assert by_action[action]["details"] == {"collection": "notes", "doc_id": "d1"}, action


def test_a_generated_document_id_is_the_one_logged(app_client, h, admin_id):
    resp = app_client.post("/docs/notes", json={"data": {"n": 1}}, headers=h)
    assert resp.status_code == 201
    doc_id = resp.json()["id"]
    (entry,) = [e for e in _logs(app_client, h) if e["action"] == "doc_insert"]
    assert entry["details"] == {"collection": "notes", "doc_id": doc_id}
    assert entry["user_id"] == admin_id


def test_a_failed_login_names_the_username_tried_but_no_user(app_client, h):
    resp = app_client.post("/auth/login", json={"username": "admin", "password": "wrong-one"})
    assert resp.status_code == 401
    (entry,) = [e for e in _logs(app_client, h) if e["action"] == "login_failed"]
    assert entry["user_id"] is None
    assert entry["details"] == {"username": "admin"}


def test_a_login_is_logged_under_the_user_who_logged_in(app_client, h):
    bob, _ = _register_and_login(app_client, "bob")
    entries = [e for e in _logs(app_client, h) if e["action"] == "login_success"]
    assert [e["user_id"] for e in entries if e["username"] == "bob"] == [bob]


def test_a_refused_write_and_a_delete_of_nothing_leave_no_entry(app_client, h):
    _, reader = _register_and_login(app_client, "reader")
    assert app_client.put("/kv/k", json={"value": 1}, headers=reader).status_code == 403
    assert app_client.post("/docs/c", json={"data": {}}, headers=reader).status_code == 403
    assert app_client.delete("/kv/missing", headers=h).status_code == 404
    assert app_client.delete("/docs/c/missing", headers=h).status_code == 404
    assert app_client.put("/docs/c/missing", json={"data": {}}, headers=h).status_code == 404

    wanted = {"kv_set", "kv_delete", "doc_insert", "doc_update", "doc_delete"}
    assert _actions(_logs(app_client, h), wanted) == []


def test_deactivation_names_the_admin_and_the_target(app_client, h, admin_id):
    bob, _ = _register_and_login(app_client, "bob")
    assert app_client.delete(f"/admin/users/{bob}", headers=h).status_code == 200
    (entry,) = [e for e in _logs(app_client, h) if e["action"] == "user_deactivated"]
    assert entry["user_id"] == admin_id
    assert entry["details"] == {"target_user": bob}


def test_the_event_type_filter_returns_only_that_type(app_client, h):
    _register_and_login(app_client, "bob")
    app_client.put("/kv/k", json={"value": 1}, headers=h)

    for event_type in ("auth", "query"):
        logs = _logs(app_client, h, event_type=event_type)
        assert logs, event_type
        assert {e["event_type"] for e in logs} == {event_type}
    assert _logs(app_client, h, event_type="no-such-type") == []


def test_paging_walks_the_log_newest_first_without_overlap(app_client, h):
    for i in range(3):
        app_client.put(f"/kv/k{i}", json={"value": i}, headers=h)
    everything = _logs(app_client, h)
    ids = [e["id"] for e in everything]
    assert ids == sorted(ids, reverse=True)

    pages = [_logs(app_client, h, limit=2, offset=o) for o in range(0, len(ids), 2)]
    assert [e["id"] for page in pages for e in page] == ids
    assert _logs(app_client, h, limit=2, offset=len(ids)) == []


def test_the_chain_verifies_after_a_session_and_its_head_is_the_newest_entry(app_client, h):
    bob, bh = _register_and_login(app_client, "bob")
    app_client.put(f"/admin/users/{bob}/role", json={"role": "read_write"}, headers=h)
    app_client.put("/kv/k", json={"value": 1}, headers=bh)

    newest = _logs(app_client, h, limit=1)[0]
    resp = app_client.get("/admin/audit/verify", headers=h)
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is True
    assert body["checkpoint"] == {"last_id": newest["id"], "head": newest["entry_hash"]}
