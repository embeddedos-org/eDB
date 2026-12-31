"""A graph node id may hold a slash."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def nodes(app_client, h):
    for node in ("src/main.py", "b"):
        app_client.post("/graph/nodes", json={"label": "n", "node_id": node}, headers=h)
    edge = {"source_id": "src/main.py", "target_id": "b", "relationship": "r"}
    app_client.post("/graph/edges", json=edge, headers=h)


@pytest.mark.parametrize("path", ["/graph/nodes/src/main.py", "/graph/nodes/src%2Fmain.py"])
def test_read_edges_and_delete(app_client, h, nodes, path):
    assert app_client.get(path, headers=h).json()["id"] == "src/main.py"
    assert app_client.get(f"{path}/edges", headers=h).json()["count"] == 1
    assert app_client.delete(path, headers=h).status_code == 200
    assert app_client.get(path, headers=h).status_code == 404


def test_a_plain_id_is_unchanged(app_client, h, nodes):
    assert app_client.get("/graph/nodes/b", headers=h).json()["id"] == "b"
    assert app_client.get("/graph/nodes/b/edges?direction=in", headers=h).json()["count"] == 1
    assert app_client.get("/graph/nodes", headers=h).json()["count"] == 2
