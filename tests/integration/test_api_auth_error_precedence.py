"""Which error a request gets when more than one thing is wrong with it.

get_current_user() and require_permission() are tested on their own in
tests/unit/test_unit_dependencies.py, but not through the HTTP stack, where
FastAPI also checks the body and the route looks the resource up. These tests
pin the order a client sees: no or bad token (401) before a missing permission
(403), and both before a bad body (422) or a missing resource (404). A caller
without the right to act must not learn whether a key or document exists.
"""

from typing import Any

import pytest

from edb.auth.models import Role, UserCreate

PASSWORD = "Precede@12345678!"

PROTECTED = [
    ("GET", "/docs/collections"),
    ("GET", "/kv/keys"),
    ("GET", "/graph/stats"),
    ("GET", "/sql/tables"),
    ("GET", "/admin/users"),
    ("GET", "/auth/me"),
]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def h(admin_token: str) -> dict[str, str]:
    return _auth(admin_token)


@pytest.fixture
def reader_tokens(app_client: Any) -> dict[str, Any]:
    state = app_client.app.state.edb
    state.user_manager.create_user(
        UserCreate(username="reader", password=PASSWORD, role=Role.READ_ONLY)
    )
    resp = app_client.post("/auth/login", json={"username": "reader", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


@pytest.fixture
def reader(reader_tokens: dict[str, Any]) -> dict[str, str]:
    return _auth(reader_tokens["access_token"])


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_no_token_is_401_with_a_bearer_challenge(app_client, method, path):
    resp = app_client.request(method, path)
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Missing authentication token"}
    assert resp.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("authorization", ["Basic dXNlcjpwYXNz", "Bearer", "Token abc", ""])
def test_a_header_that_is_not_a_bearer_token_counts_as_no_token(app_client, authorization):
    resp = app_client.get("/kv/keys", headers={"Authorization": authorization})
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Missing authentication token"}


def test_a_token_that_does_not_verify_is_401_invalid(app_client):
    resp = app_client.get("/kv/keys", headers=_auth("not.a.jwt"))
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid or expired token"}
    assert resp.headers["www-authenticate"] == "Bearer"


def test_a_refresh_token_is_refused_as_an_access_token(app_client, reader_tokens):
    resp = app_client.get("/kv/keys", headers=_auth(reader_tokens["refresh_token"]))
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid token type"}


def test_the_bearer_scheme_is_matched_without_regard_to_case(app_client, reader_tokens):
    token = reader_tokens["access_token"]
    for scheme in ("bearer", "BEARER"):
        resp = app_client.get("/kv/keys", headers={"Authorization": f"{scheme} {token}"})
        assert resp.status_code == 200, (scheme, resp.text)


def test_no_token_is_401_before_the_body_is_checked(app_client):
    # The body is invalid (value missing), but an anonymous caller gets 401.
    resp = app_client.put("/kv/k", json={"ttl": "soon"})
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Missing authentication token"}


def test_no_token_is_401_before_the_resource_is_looked_up(app_client):
    for method, path in (("GET", "/kv/missing"), ("GET", "/docs/c/missing")):
        resp = app_client.request(method, path)
        assert resp.status_code == 401, path


def test_a_missing_permission_is_403_before_the_body_is_checked(app_client, reader):
    resp = app_client.put("/kv/k", json={"ttl": "soon"}, headers=reader)
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Permission denied: db:write"}


@pytest.mark.parametrize(
    ("path", "permission"),
    [
        ("/kv/missing", "db:delete"),
        ("/docs/c/missing", "db:delete"),
        ("/graph/nodes/x", "db:delete"),
    ],
)
def test_a_missing_permission_is_403_whether_or_not_the_resource_exists(
    app_client, reader, path, permission
):
    resp = app_client.delete(path, headers=reader)
    assert resp.status_code == 403
    assert resp.json() == {"detail": f"Permission denied: {permission}"}


def test_with_permission_a_bad_body_is_422_with_a_list_of_errors(app_client, h):
    resp = app_client.put("/kv/k", json={"ttl": "soon"}, headers=h)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert isinstance(detail, list)
    assert {tuple(e["loc"]) for e in detail} == {("body", "value"), ("body", "ttl")}


@pytest.mark.parametrize(
    ("method", "path", "detail"),
    [
        ("GET", "/kv/missing", "Key not found"),
        ("DELETE", "/kv/missing", "Key not found"),
        ("GET", "/docs/c/missing", "Document not found"),
        ("DELETE", "/docs/c/missing", "Document not found"),
        ("GET", "/graph/nodes/missing", "Node not found"),
        ("DELETE", "/graph/nodes/missing", "Node not found"),
    ],
)
def test_with_permission_a_missing_resource_is_404_with_a_string_detail(
    app_client, h, method, path, detail
):
    resp = app_client.request(method, path, headers=h)
    assert resp.status_code == 404
    assert resp.json() == {"detail": detail}


def test_an_unknown_path_is_404_without_asking_for_a_token(app_client):
    resp = app_client.get("/no/such/route")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}
    assert "www-authenticate" not in resp.headers
