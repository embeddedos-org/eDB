"""Which role may call which route, checked over HTTP for every store.

The existing integration tests check a read-only user against POST /sql/tables,
POST /sql/execute, DELETE /sql/tables/{t}/delete and the admin routes. The
document, key-value and graph routes, the SQL row routes, and a read_write
user against the admin routes were not checked through the API: a route wired
to the wrong permission (DB_READ instead of DB_WRITE, say) passed every test.
"""

from typing import Any

import pytest

from edb.auth.models import Role, UserCreate

PASSWORD = "Matrix@12345678!"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _user_headers(client: Any, username: str, role: Role) -> dict[str, str]:
    state = client.app.state.edb
    state.user_manager.create_user(UserCreate(username=username, password=PASSWORD, role=role))
    resp = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return _auth(resp.json()["access_token"])


@pytest.fixture
def h(admin_token: str) -> dict[str, str]:
    return _auth(admin_token)


@pytest.fixture
def reader(app_client: Any) -> dict[str, str]:
    return _user_headers(app_client, "reader", Role.READ_ONLY)


@pytest.fixture
def writer(app_client: Any) -> dict[str, str]:
    return _user_headers(app_client, "writer", Role.READ_WRITE)


@pytest.fixture
def seeded(app_client: Any, h: dict[str, str]) -> None:
    """One row, document, key, node pair and edge, written by the admin."""
    resp = app_client.post(
        "/sql/tables",
        json={
            "name": "items",
            "columns": [
                {"name": "id", "col_type": "INTEGER", "primary_key": True},
                {"name": "name", "col_type": "TEXT"},
            ],
        },
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    calls = [
        ("post", "/sql/tables/items/insert", {"data": {"id": 1, "name": "bolt"}}),
        ("post", "/docs/notes", {"data": {"n": 1}, "doc_id": "d1"}),
        ("put", "/kv/k1", {"value": "v"}),
        ("post", "/graph/nodes", {"label": "P", "node_id": "a"}),
        ("post", "/graph/nodes", {"label": "P", "node_id": "b"}),
        ("post", "/graph/edges", {"source_id": "a", "target_id": "b", "relationship": "R"}),
    ]
    for method, path, body in calls:
        resp = getattr(app_client, method)(path, json=body, headers=h)
        assert resp.status_code in (200, 201), (path, resp.text)


# (method, path, body, permission the route needs)
WRITE_ROUTES = [
    ("POST", "/docs/notes", {"data": {"n": 2}}, "db:write"),
    ("PUT", "/docs/notes/d1", {"data": {"n": 9}}, "db:write"),
    ("DELETE", "/docs/notes/d1", None, "db:delete"),
    ("PUT", "/kv/k2", {"value": 1}, "db:write"),
    ("DELETE", "/kv/k1", None, "db:delete"),
    ("POST", "/graph/nodes", {"label": "P"}, "db:write"),
    ("POST", "/graph/edges", {"source_id": "b", "target_id": "a", "relationship": "R"}, "db:write"),
    ("DELETE", "/graph/nodes/a", None, "db:delete"),
    ("POST", "/sql/tables/items/insert", {"data": {"id": 2, "name": "nut"}}, "db:write"),
    ("PUT", "/sql/tables/items/update", {"data": {"name": "x"}, "where": {"id": 1}}, "db:write"),
    ("DELETE", "/sql/tables/items/delete", {"where": {"id": 1}}, "db:delete"),
]

READ_ROUTES = [
    ("GET", "/docs/collections", None),
    ("GET", "/docs/notes/d1", None),
    ("POST", "/docs/notes/find", {"filter": {"n": 1}}),
    ("GET", "/kv/keys", None),
    ("GET", "/kv/k1", None),
    ("GET", "/graph/nodes", None),
    ("GET", "/graph/nodes/a", None),
    ("GET", "/graph/nodes/a/edges", None),
    ("POST", "/graph/traverse", {"start_id": "a"}),
    ("GET", "/graph/stats", None),
    ("GET", "/sql/tables", None),
    ("GET", "/sql/tables/items", None),
    ("POST", "/sql/tables/items/select", {}),
]

ADMIN_ROUTES = [
    ("GET", "/admin/users", None, "admin:users"),
    ("PUT", "/admin/users/someone/role", {"role": "read_only"}, "admin:roles"),
    ("DELETE", "/admin/users/someone", None, "admin:users"),
    ("PUT", "/admin/users/someone/activate", None, "admin:users"),
    ("GET", "/admin/audit", None, "admin:audit"),
    ("GET", "/admin/audit/verify", None, "admin:audit"),
    ("GET", "/admin/stats", None, "admin:users"),
    ("POST", "/sql/execute", {"sql": "SELECT 1"}, "db:raw_sql"),
]


def _call(client: Any, method: str, path: str, body: Any, headers: dict[str, str]) -> Any:
    return client.request(method, path, json=body, headers=headers)


def _ids(routes: list[tuple[Any, ...]]) -> list[str]:
    return [f"{r[0]} {r[1]}" for r in routes]


@pytest.mark.parametrize(
    ("method", "path", "body", "permission"), WRITE_ROUTES, ids=_ids(WRITE_ROUTES)
)
def test_a_reader_is_refused_every_write_with_the_permission_named(
    app_client, seeded, reader, method, path, body, permission
):
    resp = _call(app_client, method, path, body, reader)
    assert resp.status_code == 403, resp.text
    assert resp.json() == {"detail": f"Permission denied: {permission}"}


@pytest.mark.parametrize(
    ("method", "path", "body", "permission"), WRITE_ROUTES, ids=_ids(WRITE_ROUTES)
)
def test_a_writer_may_make_every_write(app_client, seeded, writer, method, path, body, permission):
    resp = _call(app_client, method, path, body, writer)
    assert resp.status_code in (200, 201), resp.text


@pytest.mark.parametrize(("method", "path", "body"), READ_ROUTES, ids=_ids(READ_ROUTES))
def test_a_reader_may_call_every_read_route(app_client, seeded, reader, method, path, body):
    resp = _call(app_client, method, path, body, reader)
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(
    ("method", "path", "body", "permission"), ADMIN_ROUTES, ids=_ids(ADMIN_ROUTES)
)
def test_a_writer_is_refused_every_admin_route(app_client, writer, method, path, body, permission):
    resp = _call(app_client, method, path, body, writer)
    assert resp.status_code == 403, resp.text
    assert resp.json() == {"detail": f"Permission denied: {permission}"}


def test_a_refused_write_changes_nothing(app_client, seeded, reader, h):
    for method, path, body, _ in WRITE_ROUTES:
        assert _call(app_client, method, path, body, reader).status_code == 403
    assert app_client.get("/docs/notes/d1", headers=h).json()["data"] == {"n": 1}
    assert app_client.get("/kv/keys", headers=h).json() == {"keys": ["k1"]}
    assert app_client.get("/graph/stats", headers=h).json() == {"node_count": 2, "edge_count": 1}
    rows = app_client.get("/sql/tables/items", headers=h).json()["rows"]
    assert rows == [{"id": 1, "name": "bolt"}]


def test_a_reader_promoted_mid_session_may_write_with_the_same_token(app_client, reader, h):
    assert app_client.put("/kv/k", json={"value": 1}, headers=reader).status_code == 403
    me = app_client.get("/auth/me", headers=reader).json()
    resp = app_client.put(f"/admin/users/{me['id']}/role", json={"role": "read_write"}, headers=h)
    assert resp.status_code == 200, resp.text

    assert app_client.put("/kv/k", json={"value": 1}, headers=reader).status_code == 200
    # read_write still lacks the admin permissions.
    assert app_client.get("/admin/users", headers=reader).status_code == 403
