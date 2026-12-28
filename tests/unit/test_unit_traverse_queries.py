"""traverse() does not run a query for each node it reaches."""

from edb.core.database import Database


def test_one_statement_for_each_expanded_node():
    with Database(":memory:") as db:
        g = db.graph
        g.add_node("Hub", {"h": 1}, "hub")
        for i in range(50):
            g.add_node("Leaf", {"i": i}, f"n{i}")
            g.add_edge("hub", f"n{i}", "r")
        statements: list[str] = []
        db.engine.conn.set_trace_callback(statements.append)
        nodes = g.traverse("hub")
        db.engine.conn.set_trace_callback(None)
        assert len(statements) == 2  # the start node, and its edges
        assert nodes[0] == {"id": "hub", "label": "Hub", "properties": {"h": 1}}
        assert nodes[1:] == [g.get_node(f"n{i}") for i in range(50)]


def test_an_edge_to_a_missing_node_is_followed_but_not_returned():
    with Database(":memory:") as db:
        g = db.graph
        for node in "abc":
            g.add_node("L", node_id=node)
        g.add_edge("a", "b", "r")
        g.add_edge("b", "c", "r")
        db.engine.execute("DELETE FROM _graph_nodes WHERE node_id = 'b'")
        assert [n["id"] for n in g.traverse("a", depth=2)] == ["a", "c"]
        assert [n["id"] for n in g.traverse("a", "r", 2)] == ["a", "c"]
        assert [n["id"] for n in g.traverse("a", "other", 2)] == ["a"]
