"""Integration tests for PUT /admin/users/{user_id}/activate (eDB#272).

A deactivated user could not be reactivated through any route. Deactivation
does not revoke tokens, so reactivating must not bring back the ones issued
before it.
"""

from datetime import datetime, timedelta

import pytest

from edb.auth.models import Role, UserCreate

BOB = {"username": "bob", "password": "Bob@123456789!x"}


class _FiveSecondsAgo(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) - timedelta(seconds=5)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def h(admin_token):
    return _auth(admin_token)


@pytest.fixture
def bob(app_client):
    state = app_client.app.state.edb
    return state.user_manager.create_user(UserCreate(**BOB, role=Role.READ_WRITE))


def _login(client):
    resp = client.post("/auth/login", json=BOB)
    assert resp.status_code == 200
    return resp.json()


def test_reactivated_user_can_log_in_again(app_client, h, bob):
    assert app_client.delete(f"/admin/users/{bob.id}", headers=h).status_code == 200
    assert app_client.post("/auth/login", json=BOB).status_code == 401

    resp = app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
    assert resp.status_code == 200
    assert resp.json()["message"] == "User reactivated; they must log in again"
    tokens = _login(app_client)
    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 200


def test_tokens_from_before_the_deactivation_stay_revoked(app_client, h, bob, monkeypatch):
    # Issued 5 seconds ago: a token from the same second as the cutoff is kept
    # on purpose (iat has whole-second precision), see test_api_token_revocation.
    with monkeypatch.context() as m:
        m.setattr("edb.auth.jwt_handler.datetime", _FiveSecondsAgo)
        old = _login(app_client)
    assert app_client.delete(f"/admin/users/{bob.id}", headers=h).status_code == 200
    assert app_client.put(f"/admin/users/{bob.id}/activate", headers=h).status_code == 200

    assert app_client.get("/auth/me", headers=_auth(old["access_token"])).status_code == 401
    resp = app_client.post("/auth/refresh", json={"refresh_token": old["refresh_token"]})
    assert resp.status_code == 401


def test_reactivating_an_active_user_changes_nothing(app_client, h, bob, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr("edb.auth.jwt_handler.datetime", _FiveSecondsAgo)
        tokens = _login(app_client)
    resp = app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
    assert resp.status_code == 200
    assert resp.json()["message"] == "User is already active"
    # No tokens were revoked: the session keeps working.
    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 200


def test_reactivating_an_unknown_user_returns_404(app_client, h):
    assert app_client.put("/admin/users/no-such-id/activate", headers=h).status_code == 404


def test_reactivation_needs_the_admin_role(app_client, h, bob):
    assert app_client.delete(f"/admin/users/{bob.id}", headers=h).status_code == 200
    state = app_client.app.state.edb
    state.user_manager.create_user(
        UserCreate(username="carol", password="Carol@12345678!", role=Role.READ_WRITE)
    )
    login = app_client.post(
        "/auth/login", json={"username": "carol", "password": "Carol@12345678!"}
    )
    carol = _auth(login.json()["access_token"])
    assert app_client.put(f"/admin/users/{bob.id}/activate", headers=carol).status_code == 403


def test_reactivation_is_audited(app_client, h, bob):
    assert app_client.delete(f"/admin/users/{bob.id}", headers=h).status_code == 200
    assert app_client.put(f"/admin/users/{bob.id}/activate", headers=h).status_code == 200
    logs = app_client.get("/admin/audit?event_type=admin", headers=h).json()["logs"]
    entries = [log for log in logs if log["action"] == "user_reactivated"]
    assert len(entries) == 1
    assert bob.id in str(entries[0]["details"])
