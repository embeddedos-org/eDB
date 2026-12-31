"""GET /admin/stats covers every store."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_the_graph_and_the_indexes_are_counted(app_client, auth):
    db = app_client.app.state.edb.database
    node = db.graph.add_node("L")["id"]
    db.graph.add_node("L")
    db.graph.add_edge(node, node, "r")
    db.fts.create_index("articles", ["title"])
    stats = app_client.get("/admin/stats", headers=auth).json()
    assert (stats["graph_nodes"], stats["graph_edges"]) == (2, 1)
    assert stats["fts_indexes"] == ["articles"]
    assert set(stats) == {
        "tables", "collections", "kv_count", "graph_nodes", "graph_edges", "fts_indexes",
        "audit_entries", "users",
    }
