"""An empty node_id is refused, not replaced by a random one."""

import pytest

from edb.core.database import Database


def test_store():
    with Database(":memory:") as db:
        with pytest.raises(ValueError, match="node_id must not be empty"):
            db.graph.add_node("person", node_id="")
        assert db.graph.node_count() == 0
        assert db.graph.add_node("person")["id"]
        assert db.graph.add_node("person", node_id="a")["id"] == "a"


def test_route(app_client, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    resp = app_client.post("/graph/nodes", json={"label": "p", "node_id": ""}, headers=h)
    assert resp.status_code == 422
    assert app_client.post("/graph/nodes", json={"label": "p"}, headers=h).status_code == 201
