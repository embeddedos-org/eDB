"""Boundary values of the /auth request bodies, through the HTTP API.

The existing tests send one weak and one over-long password to /auth/register
and a missing field to /auth/password. The edges were not checked: usernames
of exactly 3 and 50 characters against 2 and 51, the 72-byte bcrypt limit
counted in bytes rather than characters (so a short non-ASCII password can be
too long), the split between the model's 422 and the strength check's 400 on
/auth/password, a non-ASCII username round-tripping through login and
/auth/me, and logout given a refresh token that is not the caller's.
"""

from typing import Any

import pytest

GOOD = "Edge@12345678!"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client: Any, username: str, password: str = GOOD) -> Any:
    return client.post("/auth/register", json={"username": username, "password": password})


def _login(client: Any, username: str, password: str = GOOD) -> Any:
    return client.post("/auth/login", json={"username": username, "password": password})


def _error_locs(resp: Any) -> set[tuple[Any, ...]]:
    return {tuple(e["loc"]) for e in resp.json()["detail"]}


@pytest.mark.parametrize(("length", "status"), [(2, 422), (3, 201), (50, 201), (51, 422)])
def test_username_length_boundaries(app_client, length, status):
    resp = _register(app_client, "u" * length)
    assert resp.status_code == status, resp.text
    if status == 422:
        assert _error_locs(resp) == {("body", "username")}
    else:
        assert resp.json()["username"] == "u" * length
        assert _login(app_client, "u" * length).status_code == 200


@pytest.mark.parametrize("password", ["Aa1!xyz", "Aa1!" + "x" * 125])
def test_a_password_outside_8_to_128_characters_is_a_422_on_the_field(app_client, password):
    resp = _register(app_client, "newbie", password)
    assert resp.status_code == 422
    assert _error_locs(resp) == {("body", "password")}


def test_a_72_byte_password_is_accepted_and_a_73_byte_one_is_not(app_client):
    exact = "Aa1!" + "x" * 68
    assert len(exact.encode()) == 72
    assert _register(app_client, "exact", exact).status_code == 201
    assert _login(app_client, "exact", exact).status_code == 200
    # bcrypt would ignore everything past byte 72, so a near miss must not log in.
    assert _login(app_client, "exact", exact[:-1] + "y").status_code == 401

    resp = _register(app_client, "over", exact + "x")
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("Password too long")


def test_the_password_limit_counts_bytes_not_characters(app_client):
    # 39 characters, well under the model's 128, but 74 bytes in UTF-8.
    password = "Aa1!" + "é" * 35
    resp = _register(app_client, "accented", password)
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("Password too long")

    fits = "Aa1!" + "é" * 34  # exactly 72 bytes
    assert _register(app_client, "accented", fits).status_code == 201
    assert _login(app_client, "accented", fits).status_code == 200
    assert _login(app_client, "accented", "Aa1!" + "é" * 33 + "e").status_code == 401


def test_a_non_ascii_username_round_trips_through_login_and_me(app_client):
    name = "Zoë_用户_🙂"
    resp = _register(app_client, name)
    assert resp.status_code == 201, resp.text
    resp = _login(app_client, name)
    assert resp.status_code == 200
    me = app_client.get("/auth/me", headers=_auth(resp.json()["access_token"])).json()
    assert me["username"] == name
    assert me["role"] == "read_only"


def test_an_unknown_user_and_a_wrong_password_get_the_same_401(app_client):
    _register(app_client, "known")
    unknown = _login(app_client, "nobody-here")
    wrong = _login(app_client, "known", "Wrong@12345678!")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json() == {"detail": "Invalid username or password"}


@pytest.mark.parametrize(
    ("body", "locs"),
    [
        ({"username": "admin"}, {("body", "password")}),
        ({"password": GOOD}, {("body", "username")}),
        ({"username": 123, "password": GOOD}, {("body", "username")}),
    ],
)
def test_a_malformed_login_body_is_a_422_naming_the_field(app_client, body, locs):
    resp = app_client.post("/auth/login", json=body)
    assert resp.status_code == 422
    assert _error_locs(resp) == locs


def test_password_change_splits_422_for_length_from_400_for_strength(app_client, admin_token):
    h = _auth(admin_token)
    current = "Admin@12345678!"

    resp = app_client.post(
        "/auth/password", json={"current_password": current, "new_password": "Aa1!xyz"}, headers=h
    )
    assert resp.status_code == 422
    assert _error_locs(resp) == {("body", "new_password")}

    over = "Aa1!" + "é" * 35  # 39 characters, 74 bytes
    resp = app_client.post(
        "/auth/password", json={"current_password": current, "new_password": over}, headers=h
    )
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("Password too long")

    # Neither attempt changed the password or ended the session.
    assert app_client.get("/auth/me", headers=h).status_code == 200
    assert _login(app_client, "admin", current).status_code == 200


def test_logout_does_not_revoke_someone_elses_refresh_token(app_client):
    for name in ("alice", "bob"):
        assert _register(app_client, name).status_code == 201
    alice = _login(app_client, "alice").json()
    bob = _login(app_client, "bob").json()

    resp = app_client.post(
        "/auth/logout",
        json={"refresh_token": bob["refresh_token"]},
        headers=_auth(alice["access_token"]),
    )
    assert resp.status_code == 200
    assert app_client.get("/auth/me", headers=_auth(alice["access_token"])).status_code == 401
    resp = app_client.post("/auth/refresh", json={"refresh_token": bob["refresh_token"]})
    assert resp.status_code == 200


def test_logout_with_an_unusable_refresh_token_still_ends_the_session(app_client):
    assert _register(app_client, "carol").status_code == 201
    tokens = _login(app_client, "carol").json()
    resp = app_client.post(
        "/auth/logout", json={"refresh_token": "not-a-jwt"}, headers=_auth(tokens["access_token"])
    )
    assert resp.status_code == 200
    assert app_client.get("/auth/me", headers=_auth(tokens["access_token"])).status_code == 401
    # The real refresh token was not named, so it still works.
    resp = app_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 200
