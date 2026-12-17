"""Integration tests for token revocation: logout, single-use refresh tokens and
password changes."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

ADMIN = {"username": "admin", "password": "Admin@12345678!"}


def _login(client):
    resp = client.post("/auth/login", json=ADMIN)
    assert resp.status_code == 200
    return resp.json()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_logout_revokes_access_and_refresh_tokens(app_client):
    tokens = _login(app_client)
    resp = app_client.post(
        "/auth/logout",
        json={"refresh_token": tokens["refresh_token"]},
        headers=_auth(tokens["access_token"]),
    )
    assert resp.status_code == 200

    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 401
    resp = app_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 401


def test_logout_leaves_other_sessions_working(app_client):
    first = _login(app_client)
    second = _login(app_client)

    resp = app_client.post("/auth/logout", headers=_auth(first["access_token"]))
    assert resp.status_code == 200

    assert app_client.get("/auth/me", headers=_auth(second["access_token"])).status_code == 200


def test_refresh_token_is_single_use(app_client):
    tokens = _login(app_client)
    body = {"refresh_token": tokens["refresh_token"]}

    assert app_client.post("/auth/refresh", json=body).status_code == 200
    assert app_client.post("/auth/refresh", json=body).status_code == 401


NEW_PASSWORD = "Admin@NewPass9876!"


class _FiveSecondsAgo(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) - timedelta(seconds=5)


def _login_earlier(client, monkeypatch):
    """Log in with tokens issued 5 seconds ago.

    A token issued in the same second as a password change is kept (iat has
    whole-second precision), so the sessions that must be cut off are issued
    earlier on purpose; otherwise these tests would depend on timing.
    """
    with monkeypatch.context() as m:
        m.setattr("edb.auth.jwt_handler.datetime", _FiveSecondsAgo)
        return _login(client)


def _change_password(client, tokens, current_password):
    body = {"current_password": current_password, "new_password": NEW_PASSWORD}
    return client.post("/auth/password", json=body, headers=_auth(tokens["access_token"]))


def test_password_change_signs_out_every_existing_session(app_client, monkeypatch):
    other = _login_earlier(app_client, monkeypatch)
    own = _login_earlier(app_client, monkeypatch)

    resp = _change_password(app_client, own, ADMIN["password"])
    assert resp.status_code == 200
    assert "log in again" in resp.json()["message"]

    for tokens in (other, own):
        assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 401
        resp = app_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        assert resp.status_code == 401


def test_login_after_a_password_change_works(app_client, monkeypatch):
    old = _login_earlier(app_client, monkeypatch)
    assert _change_password(app_client, old, ADMIN["password"]).status_code == 200

    resp = app_client.post("/auth/login", json={"username": "admin", "password": NEW_PASSWORD})
    assert resp.status_code == 200
    fresh = resp.json()
    assert app_client.get("/auth/me", headers=_auth(fresh["access_token"])).status_code == 200
    body = {"refresh_token": fresh["refresh_token"]}
    assert app_client.post("/auth/refresh", json=body).status_code == 200


def test_failed_password_change_signs_nobody_out(app_client, monkeypatch):
    tokens = _login_earlier(app_client, monkeypatch)
    assert _change_password(app_client, tokens, "wrong-password").status_code == 400
    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 200


def test_refresh_token_without_a_subject_returns_401(app_client):
    state = app_client.app.state.edb
    now = datetime.now(UTC)
    claims = {"type": "refresh", "jti": "no-sub", "iat": now, "exp": now + timedelta(minutes=5)}
    token = jwt.encode(claims, state.config.jwt_secret, algorithm="HS256")
    assert app_client.post("/auth/refresh", json={"refresh_token": token}).status_code == 401


def _without_jti(client, token):
    """The same token, re-signed without its jti (as tokens were before jti existed)."""
    secret = client.app.state.edb.config.jwt_secret
    claims = jwt.decode(token, secret, algorithms=["HS256"])
    claims.pop("jti")
    return jwt.encode(claims, secret, algorithm="HS256")


def test_access_token_without_jti_returns_401(app_client):
    token = _without_jti(app_client, _login(app_client)["access_token"])
    assert app_client.get("/auth/me", headers=_auth(token)).status_code == 401


def test_refresh_token_without_jti_returns_401(app_client):
    # It could not be retired after use, so it would mint access tokens forever.
    token = _without_jti(app_client, _login(app_client)["refresh_token"])
    assert app_client.post("/auth/refresh", json={"refresh_token": token}).status_code == 401


def _reclaim(client, token, **claims):
    """The same token, re-signed with some claims replaced or removed (value None)."""
    secret = client.app.state.edb.config.jwt_secret
    payload = jwt.decode(token, secret, algorithms=["HS256"])
    for name, value in claims.items():
        if value is None:
            payload.pop(name, None)
        else:
            payload[name] = value
    return jwt.encode(payload, secret, algorithm="HS256")


# A signed token whose jti, sub or iat is not the type the blacklist can use.
# Nothing in JWT or JSON constrains these claims, and the blacklist binds jti
# and sub as SQLite parameters and compares iat as an integer, so these used to
# raise out of the query and reach the client as a 500 instead of a 401.
MALFORMED_CLAIMS = [
    {"jti": ["a", "b"]},
    {"jti": {"a": 1}},
    {"jti": 12345},
    {"jti": ""},
    {"sub": ["a"]},
    {"sub": {"a": 1}},
    {"sub": 7},
    {"iat": "not-a-number"},
    {"iat": ["a"]},
    {"iat": True},
]


@pytest.mark.parametrize("claims", MALFORMED_CLAIMS)
def test_access_token_with_malformed_claims_returns_401(app_client, claims):
    token = _reclaim(app_client, _login(app_client)["access_token"], **claims)
    assert app_client.get("/auth/me", headers=_auth(token)).status_code == 401


@pytest.mark.parametrize("claims", MALFORMED_CLAIMS)
def test_refresh_token_with_malformed_claims_returns_401(app_client, claims):
    token = _reclaim(app_client, _login(app_client)["refresh_token"], **claims)
    assert app_client.post("/auth/refresh", json={"refresh_token": token}).status_code == 401


def test_logout_with_a_malformed_jti_does_not_error(app_client):
    # _revoke() must not try to blacklist a jti it cannot store.
    tokens = _login(app_client)
    token = _reclaim(app_client, tokens["refresh_token"], jti=["a", "b"])
    resp = app_client.post(
        "/auth/logout",
        json={"refresh_token": token},
        headers=_auth(tokens["access_token"]),
    )
    assert resp.status_code == 200
    # The real access token used for the logout is still revoked.
    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 401


# A password change and a logout are written to the audit log (eDB#466).


def _auth_audit(client):
    """(action, username) of each auth entry other than the logins, oldest first."""
    logs = client.app.state.edb.audit.get_logs(event_type="auth", limit=1000)
    entries = sorted(logs, key=lambda e: e["id"])
    return [(e["action"], e["username"]) for e in entries if not e["action"].startswith("login")]


def test_a_password_change_is_audited_without_the_password(app_client, monkeypatch):
    own = _login_earlier(app_client, monkeypatch)
    assert _change_password(app_client, own, ADMIN["password"]).status_code == 200
    assert _auth_audit(app_client) == [("password_changed", "admin")]
    logs = app_client.app.state.edb.audit.get_logs(event_type="auth", limit=1000)
    entry = next(e for e in logs if e["action"] == "password_changed")
    assert entry["user_id"] == app_client.app.state.edb.user_manager.get_by_username("admin").id
    assert NEW_PASSWORD not in str(entry) and ADMIN["password"] not in str(entry)


def test_a_password_change_with_the_wrong_current_password_is_audited(app_client):
    tokens = _login(app_client)
    assert _change_password(app_client, tokens, "not-the-password").status_code == 400
    assert _auth_audit(app_client) == [("password_change_failed", "admin")]


def test_a_password_change_refused_as_too_weak_is_not_audited(app_client):
    tokens = _login(app_client)
    body = {"current_password": ADMIN["password"], "new_password": "weakpass"}
    resp = app_client.post("/auth/password", json=body, headers=_auth(tokens["access_token"]))
    assert resp.status_code == 400
    assert _auth_audit(app_client) == []


def test_a_logout_is_audited(app_client):
    tokens = _login(app_client)
    assert app_client.post("/auth/logout", headers=_auth(tokens["access_token"])).status_code == 200
    assert _auth_audit(app_client) == [("logout", "admin")]
    again = _auth(_login(app_client)["access_token"])
    assert app_client.get("/admin/audit/verify", headers=again).json()["valid"] is True

