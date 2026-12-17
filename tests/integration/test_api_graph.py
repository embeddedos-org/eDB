"""Integration tests for the graph routes (src/edb/api/routes/graph.py, eDB#88).

test_api.py::test_graph_crud covers adding nodes and edges, reading one node
and the stats; these cover the remaining routes and their 404 paths.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def graph(app_client, h):
    """Nodes a, b (Person) and c (Company); edges a-KNOWS->b, b-KNOWS->c, c-LIKES->a.

    c is two KNOWS hops from a, so a depth-1 traversal must not reach it.
    """
    for node_id, label in (("a", "Person"), ("b", "Person"), ("c", "Company")):
        resp = app_client.post("/graph/nodes", json={"label": label, "node_id": node_id}, headers=h)
        assert resp.status_code == 201
    for src, dst, rel in (("a", "b", "KNOWS"), ("b", "c", "KNOWS"), ("c", "a", "LIKES")):
        resp = app_client.post(
            "/graph/edges",
            json={"source_id": src, "target_id": dst, "relationship": rel},
            headers=h,
        )
        assert resp.status_code == 201
    return app_client


def _ids(items):
    return sorted(item["id"] for item in items)


def _pairs(edges):
    return sorted((e["source_id"], e["target_id"]) for e in edges)


def test_get_missing_node_returns_404(app_client, h):
    resp = app_client.get("/graph/nodes/nope", headers=h)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Node not found"


def test_find_nodes_by_label_and_limit(graph, h):
    resp = graph.get("/graph/nodes", params={"label": "Person"}, headers=h)
    assert resp.status_code == 200
    assert _ids(resp.json()["nodes"]) == ["a", "b"]
    assert resp.json()["count"] == 2

    assert graph.get("/graph/nodes", headers=h).json()["count"] == 3
    resp = graph.get("/graph/nodes", params={"limit": 2}, headers=h)
    assert resp.json()["count"] == 2


def test_delete_node_then_missing(graph, h):
    assert graph.delete("/graph/nodes/b", headers=h).json() == {"deleted": True}
    assert graph.get("/graph/nodes/b", headers=h).status_code == 404
    # Its edges a-KNOWS->b and b-KNOWS->c go too; only c-LIKES->a is left.
    assert graph.get("/graph/stats", headers=h).json() == {"node_count": 2, "edge_count": 1}

    resp = graph.delete("/graph/nodes/b", headers=h)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Node not found"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ({"direction": "out"}, [("a", "b")]),
        ({"direction": "in"}, [("c", "a")]),
        ({}, [("a", "b"), ("c", "a")]),
        ({"relationship": "KNOWS"}, [("a", "b")]),
    ],
)
def test_get_edges_by_direction_and_relationship(graph, h, query, expected):
    resp = graph.get("/graph/nodes/a/edges", params=query, headers=h)
    assert resp.status_code == 200
    assert _pairs(resp.json()["edges"]) == expected
    assert resp.json()["count"] == len(expected)


def test_traverse_follows_relationship_up_to_depth(graph, h):
    body = {"start_id": "a", "relationship": "KNOWS", "depth": 1}
    resp = graph.post("/graph/traverse", json=body, headers=h)
    assert resp.status_code == 200
    assert _ids(resp.json()["nodes"]) == ["a", "b"]  # c is a second hop away

    body["depth"] = 2
    resp = graph.post("/graph/traverse", json=body, headers=h)
    assert _ids(resp.json()["nodes"]) == ["a", "b", "c"]
    assert resp.json()["count"] == 3


@pytest.mark.parametrize(
    "source_id, target_id, detail",
    [
        ("nope", "a", "source node 'nope' does not exist"),
        ("a", "nope", "target node 'nope' does not exist"),
    ],
)
def test_add_edge_with_a_missing_node_returns_404(graph, h, source_id, target_id, detail):
    # eDB#312: this was 201, storing an edge no node owns.
    resp = graph.post(
        "/graph/edges",
        json={"source_id": source_id, "target_id": target_id, "relationship": "KNOWS"},
        headers=h,
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == detail
    assert graph.get("/graph/stats", headers=h).json()["edge_count"] == 3


# Graph writes are audited, like the other stores' writes (eDB#461).


def _graph_audit(client):
    """(action, user_id, details) of each graph entry, oldest first."""
    logs = client.app.state.edb.audit.get_logs(event_type="query", limit=1000)
    entries = [e for e in logs if e["action"].startswith("graph_")]
    return [(e["action"], e["user_id"], e["details"]) for e in sorted(entries, key=lambda e: e["id"])]


def test_each_graph_write_leaves_an_audit_entry(app_client, h):
    admin = app_client.get("/auth/me", headers=h).json()["id"]
    a = app_client.post(
        "/graph/nodes",
        json={"label": "Person", "node_id": "a", "properties": {"secret": "s3cr3t"}},
        headers=h,
    )
    assert a.status_code == 201
    b = app_client.post("/graph/nodes", json={"label": "Company"}, headers=h).json()
    edge = app_client.post(
        "/graph/edges",
        json={"source_id": "a", "target_id": b["id"], "relationship": "WORKS_AT"},
        headers=h,
    ).json()
    assert app_client.delete("/graph/nodes/a", headers=h).status_code == 200

    assert _graph_audit(app_client) == [
        ("graph_add_node", admin, {"node_id": "a", "label": "Person"}),
        ("graph_add_node", admin, {"node_id": b["id"], "label": "Company"}),
        (
            "graph_add_edge",
            admin,
            {
                "edge_id": edge["id"],
                "source_id": "a",
                "target_id": b["id"],
                "relationship": "WORKS_AT",
            },
        ),
        ("graph_delete_node", admin, {"node_id": "a"}),
    ]
    assert app_client.get("/admin/audit/verify", headers=h).json()["valid"] is True


def test_a_graph_request_that_changes_nothing_leaves_no_audit_entry(app_client, h):
    assert app_client.delete("/graph/nodes/nope", headers=h).status_code == 404
    resp = app_client.post(
        "/graph/edges",
        json={"source_id": "nope", "target_id": "nope", "relationship": "KNOWS"},
        headers=h,
    )
    assert resp.status_code == 404
    assert app_client.get("/graph/nodes", headers=h).status_code == 200
    assert _graph_audit(app_client) == []

