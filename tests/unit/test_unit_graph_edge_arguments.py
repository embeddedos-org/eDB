"""add_edge() refuses a relationship or properties it could not store as they are."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize(
    ("relationship", "properties", "message"),
    [
        (None, None, "relationship must be a str, not NoneType"),
        (5, None, "relationship must be a str, not int"),
        ("r", [1], "properties must be a dict or None, not list"),
    ],
)
def test_wrong_types_are_refused(relationship, properties, message):
    with Database(":memory:") as db:
        node = db.graph.add_node("L")["id"]
        with pytest.raises(TypeError, match=message):
            db.graph.add_edge(node, node, relationship, properties)
        assert db.graph.edge_count() == 0
