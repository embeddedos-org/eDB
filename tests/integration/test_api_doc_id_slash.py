"""A document id may hold a slash."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.mark.parametrize("path", ["/docs/c/x/y", "/docs/c/x%2Fy"])
def test_read_update_delete(app_client, h, path):
    app_client.post("/docs/c", json={"data": {"a": 1}, "doc_id": "x/y"}, headers=h)
    assert app_client.get(path, headers=h).json()["data"] == {"a": 1}
    assert app_client.put(path, json={"data": {"b": 2}}, headers=h).json()["data"] == {
        "a": 1,
        "b": 2,
    }
    assert app_client.delete(path, headers=h).status_code == 200
    assert app_client.get(path, headers=h).status_code == 404


def test_the_other_routes_are_not_shadowed(app_client, h):
    app_client.post("/docs/c", json={"data": {"a": 1}, "doc_id": "d"}, headers=h)
    assert app_client.get("/docs/collections", headers=h).json() == {"collections": ["c"]}
    assert app_client.post("/docs/c/find", json={}, headers=h).json()["count"] == 1
    assert app_client.get("/docs/c/d", headers=h).json()["id"] == "d"
