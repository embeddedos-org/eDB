"""DELETE /graph/edges/{edge_id} deletes one edge."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_one_edge_is_deleted_and_the_rest_kept(app_client, auth):
    for node in "ab":
        app_client.post("/graph/nodes", json={"label": "L", "node_id": node}, headers=auth)
    edge = {"source_id": "a", "target_id": "b", "relationship": "r"}
    first, second = (
        app_client.post("/graph/edges", json=edge, headers=auth).json()["id"] for _ in range(2)
    )
    response = app_client.delete(f"/graph/edges/{first}", headers=auth)
    assert (response.status_code, response.json()) == (200, {"deleted": True})
    left = app_client.get("/graph/nodes/a/edges", headers=auth).json()["edges"]
    assert [e["id"] for e in left] == [second]
    assert app_client.app.state.edb.database.graph.node_count() == 2
    entry = app_client.app.state.edb.audit.get_logs(limit=1)[0]
    assert (entry["action"], entry["details"]) == ("graph_delete_edge", {"edge_id": first})
    again = app_client.delete(f"/graph/edges/{first}", headers=auth)
    assert (again.status_code, again.json()) == (404, {"detail": "Edge not found"})


def test_a_read_only_user_may_not(app_client):
    user = {"username": "reader", "password": "Admin@12345678!"}
    app_client.post("/auth/register", json=user)
    token = app_client.post("/auth/login", json=user).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert app_client.delete("/graph/edges/x", headers=headers).status_code == 403
