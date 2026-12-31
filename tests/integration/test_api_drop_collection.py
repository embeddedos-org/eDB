"""DELETE /docs/{collection} deletes a collection, for admins only."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_the_collection_and_its_documents_are_deleted(app_client, auth):
    for name in ("c", "c", "kept"):
        app_client.post(f"/docs/{name}", json={"data": {"a": 1}}, headers=auth)
    response = app_client.delete("/docs/c", headers=auth)
    assert (response.status_code, response.json()) == (200, {"deleted": True})
    assert app_client.get("/docs/collections", headers=auth).json() == {"collections": ["kept"]}
    assert app_client.app.state.edb.database.docs.count("c") == 0
    entry = app_client.app.state.edb.audit.get_logs(limit=1)[0]
    assert (entry["action"], entry["details"]) == ("collection_dropped", {"collection": "c"})
    assert app_client.delete("/docs/c", headers=auth).status_code == 404


def test_only_an_admin_may(app_client, auth):
    login = {"username": "writer", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=login).json()
    app_client.put(f"/admin/users/{user['id']}/role", json={"role": "read_write"}, headers=auth)
    token = app_client.post("/auth/login", json=login).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    app_client.post("/docs/c", json={"data": {}}, headers=headers)
    assert app_client.delete("/docs/c", headers=headers).status_code == 403
