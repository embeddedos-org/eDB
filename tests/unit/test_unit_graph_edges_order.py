"""get_edges() returns edges in the order they were added."""

from edb.core.database import Database


def test_edges_are_in_insertion_order():
    with Database(":memory:") as db:
        g = db.graph
        for node in "abc":
            g.add_node("n", node_id=node)
        pairs = [("a", "b"), ("b", "a"), ("a", "c"), ("c", "a"), ("a", "b")]
        added = [g.add_edge(src, dst, "r")["id"] for src, dst in pairs]
        assert [e["id"] for e in g.get_edges("a")] == added
        assert [e["id"] for e in g.get_edges("a", "out", "r")] == [added[0], added[2], added[4]]
        assert [e["id"] for e in g.get_edges("a", "in")] == [added[1], added[3]]
