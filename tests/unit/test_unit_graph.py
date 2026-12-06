"""
tests/unit/test_unit_graph.py — Real eDB GraphStore unit tests
SPDX-License-Identifier: MIT  Copyright (c) 2026 EmbeddedOS Foundation

Exercises src/edb/core/graph.py (the least-covered core module, eDB#88)
against an in-memory StorageEngine.
"""
import os
import tempfile
import threading
import time
import unittest
from typing import Any
from unittest import mock

from edb.core.engine import StorageEngine
from edb.core.graph import GraphStore


class TestGraphNodes(unittest.TestCase):
    def setUp(self):
        self.g = GraphStore(StorageEngine(":memory:"))

    def test_add_and_get_node(self):
        n = self.g.add_node("Person", {"name": "Ada"}, node_id="n1")
        self.assertEqual(n["id"], "n1")
        self.assertEqual(n["label"], "Person")
        got = self.g.get_node("n1")
        self.assertEqual(got["properties"], {"name": "Ada"})

    def test_add_node_generates_id(self):
        n = self.g.add_node("Person")
        self.assertTrue(n["id"])
        self.assertIsNotNone(self.g.get_node(n["id"]))

    def test_get_missing_node_returns_none(self):
        self.assertIsNone(self.g.get_node("nope"))

    def test_find_nodes_by_label(self):
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Person", node_id="b")
        self.g.add_node("Place", node_id="c")
        found = self.g.find_nodes("Person")
        self.assertEqual({n["id"] for n in found}, {"a", "b"})

    def test_find_nodes_empty_label(self):
        self.g.add_node("", node_id="u1")
        self.g.add_node("Person", node_id="p1")
        self.g.add_node("", node_id="u2")
        found = self.g.find_nodes(label="")
        self.assertEqual([n["id"] for n in found], ["u1", "u2"])

    def test_find_nodes_none_label_returns_every_label(self):
        """label=None stays the "any label" case after the empty-label fix."""
        self.g.add_node("", node_id="u1")
        self.g.add_node("Person", node_id="p1")
        found = self.g.find_nodes()
        self.assertEqual({n["id"] for n in found}, {"u1", "p1"})

    def test_find_nodes_rejects_non_str_label(self):
        """A non-str label raises instead of silently matching nothing.

        False is the case that motivates this: before the empty-label fix it was
        falsy and returned every node, and after it, it binds cleanly and returns
        none -- both answer a different question than the caller asked.
        """
        self.g.add_node("Person", node_id="p1")
        bad_labels: list[Any] = [False, True, 0, 1, 1.5, [], {}]
        for bad in bad_labels:
            with self.subTest(label=bad), self.assertRaises(TypeError):
                self.g.find_nodes(label=bad)

    def test_find_nodes_all(self):
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Place", node_id="b")
        self.assertEqual(len(self.g.find_nodes()), 2)

    def test_find_nodes_pages_in_insertion_order(self):
        for node_id in ("n1", "n2", "n3", "n4", "n5"):
            self.g.add_node("Person", node_id=node_id)
        pages = [self.g.find_nodes("Person", limit=2, offset=o) for o in (0, 2, 4)]
        ids = [[n["id"] for n in page] for page in pages]
        self.assertEqual(ids, [["n1", "n2"], ["n3", "n4"], ["n5"]])
        pages = [self.g.find_nodes(limit=2, offset=o) for o in (0, 2, 4)]
        ids = [[n["id"] for n in page] for page in pages]
        self.assertEqual(ids, [["n1", "n2"], ["n3", "n4"], ["n5"]])

    def test_updating_a_node_keeps_its_place_in_find_nodes(self):
        for node_id in ("n1", "n2", "n3"):
            self.g.add_node("Person", node_id=node_id)
        self.g.add_node("Admin", {"age": 30}, node_id="n1")
        self.assertEqual([n["id"] for n in self.g.find_nodes()], ["n1", "n2", "n3"])
        self.assertEqual(
            self.g.get_node("n1"), {"id": "n1", "label": "Admin", "properties": {"age": 30}}
        )

    # eDB#206: the store checks limit and offset itself, not only the route.
    def test_find_nodes_rejects_a_limit_or_offset_out_of_range(self):
        self.g.add_node("Person", node_id="a")
        for kwargs in (
            {"limit": -1},
            {"limit": 0},
            {"limit": 2**63},
            {"offset": -1},
            {"offset": 2**63},
        ):
            (name,) = kwargs
            for label in ("Person", None):
                with (
                    self.subTest(label=label, **kwargs),
                    self.assertRaisesRegex(ValueError, f"^{name} must be between"),
                ):
                    self.g.find_nodes(label, **kwargs)

    def test_find_nodes_rejects_a_limit_or_offset_that_is_not_an_int(self):
        # SQLite would convert a str or float; 1.5 used to reach it and fail there.
        for kwargs in ({"limit": 1.5}, {"limit": "2"}, {"limit": True}, {"offset": "-1"}):
            with (
                self.subTest(**kwargs),
                self.assertRaisesRegex(TypeError, "must be an int"),
            ):
                self.g.find_nodes(**kwargs)

    def test_find_nodes_accepts_the_largest_sqlite_integer(self):
        self.g.add_node("Person", node_id="a")
        self.assertEqual(len(self.g.find_nodes(limit=2**63 - 1)), 1)
        self.assertEqual(self.g.find_nodes(offset=2**63 - 1), [])

    def test_delete_node_removes_incident_edges(self):
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Person", node_id="b")
        self.g.add_edge("a", "b", "KNOWS")
        self.assertTrue(self.g.delete_node("a"))
        self.assertIsNone(self.g.get_node("a"))
        self.assertEqual(self.g.edge_count(), 0)

    def test_delete_missing_node_returns_false(self):
        self.assertFalse(self.g.delete_node("nope"))

    def test_node_count(self):
        self.assertEqual(self.g.node_count(), 0)
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Person", node_id="b")
        self.assertEqual(self.g.node_count(), 2)


class TestGraphEdges(unittest.TestCase):
    def setUp(self):
        self.g = GraphStore(StorageEngine(":memory:"))
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Person", node_id="b")
        self.g.add_node("Person", node_id="c")

    def test_add_and_get_edges_out(self):
        e = self.g.add_edge("a", "b", "KNOWS", {"since": 2020})
        self.assertEqual(e["source_id"], "a")
        self.assertEqual(e["target_id"], "b")
        out = self.g.get_edges("a", direction="out")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["relationship"], "KNOWS")
        self.assertEqual(out[0]["properties"], {"since": 2020})

    def test_get_edges_in(self):
        self.g.add_edge("a", "b", "KNOWS")
        inn = self.g.get_edges("b", direction="in")
        self.assertEqual(len(inn), 1)
        self.assertEqual(inn[0]["source_id"], "a")

    def test_get_edges_both(self):
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("c", "a", "LIKES")
        both = self.g.get_edges("a", direction="both")
        self.assertEqual(len(both), 2)

    def test_get_edges_filtered_by_relationship(self):
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("a", "c", "LIKES")
        knows = self.g.get_edges("a", relationship="KNOWS")
        self.assertEqual(len(knows), 1)
        self.assertEqual(knows[0]["target_id"], "b")

    def test_get_edges_both_filtered_by_relationship(self):
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("a", "c", "LIKES")
        self.g.add_edge("c", "a", "KNOWS")
        knows = self.g.get_edges("a", direction="both", relationship="KNOWS")
        pairs = {(e["source_id"], e["target_id"]) for e in knows}
        self.assertEqual(pairs, {("a", "b"), ("c", "a")})

    def test_get_edges_defaults_to_both_directions_as_the_route_does(self):
        # eDB#286: the store defaulted to "out", GET /graph/nodes/{id}/edges to "both".
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("c", "a", "LIKES")
        pairs = sorted((e["source_id"], e["target_id"]) for e in self.g.get_edges("a"))
        self.assertEqual(pairs, [("a", "b"), ("c", "a")])

    def test_get_edges_rejects_an_unknown_direction(self):
        # eDB#206: any other value used to be answered as "both".
        self.g.add_edge("a", "b", "KNOWS")
        for direction in ("outgoing", "OUT", "", "either"):
            with (
                self.subTest(direction=direction),
                self.assertRaisesRegex(ValueError, "direction must be"),
            ):
                # Deliberately not one of the Literal values: this checks the
                # runtime error a caller without a type checker gets.
                self.g.get_edges("a", direction=direction)  # type: ignore[arg-type]

    def test_add_edge_refuses_a_node_that_does_not_exist(self):
        # eDB#312: before, each of these was stored as an edge no node owns.
        cases = [
            ("ghost", "a", "source node 'ghost' does not exist"),
            ("a", "ghost", "target node 'ghost' does not exist"),
            ("g1", "g2", "source node 'g1' and target node 'g2' do not exist"),
        ]
        for src, dst, message in cases:
            with self.subTest(src=src, dst=dst):
                with self.assertRaises(ValueError) as ctx:
                    self.g.add_edge(src, dst, "KNOWS")
                self.assertEqual(str(ctx.exception), message)
        self.assertEqual(self.g.edge_count(), 0)
        self.assertEqual(self.g.get_edges("a", direction="both"), [])

    def test_add_edge_names_both_ends_if_they_exist_again_by_the_check(self):
        # The insert wrote nothing, but both nodes exist when the message is
        # built: they were created in between.
        with (
            mock.patch.object(GraphStore, "_node_exists", return_value=True),
            self.assertRaises(ValueError) as ctx,
        ):
            self.g.add_edge("g1", "g2", "KNOWS")
        self.assertEqual(str(ctx.exception), "source node 'g1' or target node 'g2' does not exist")

    def test_add_edge_rejects_an_id_that_is_not_a_str(self):
        for src, dst in ((None, "a"), ("a", 1), (["a"], "b")):
            with (
                self.subTest(src=src, dst=dst),
                self.assertRaisesRegex(TypeError, "must be a str"),
            ):
                self.g.add_edge(src, dst, "KNOWS")  # type: ignore[arg-type]
        self.assertEqual(self.g.edge_count(), 0)

    def test_a_node_created_after_a_refused_edge_has_no_edges(self):
        with self.assertRaises(ValueError):
            self.g.add_edge("a", "later", "KNOWS")
        self.g.add_node("Person", node_id="later")
        self.assertEqual(self.g.get_edges("later", direction="both"), [])
        self.assertEqual([n["id"] for n in self.g.traverse("a")], ["a"])

    def test_delete_edge(self):
        e = self.g.add_edge("a", "b", "KNOWS")
        self.assertTrue(self.g.delete_edge(e["id"]))
        self.assertEqual(self.g.get_edges("a"), [])

    def test_delete_missing_edge_returns_false(self):
        self.assertFalse(self.g.delete_edge("nope"))

    def test_edge_count(self):
        self.assertEqual(self.g.edge_count(), 0)
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("b", "c", "KNOWS")
        self.assertEqual(self.g.edge_count(), 2)


class TestGraphTraversal(unittest.TestCase):
    def setUp(self):
        self.g = GraphStore(StorageEngine(":memory:"))
        for nid in ("a", "b", "c", "d"):
            self.g.add_node("N", node_id=nid)
        self.g.add_edge("a", "b", "KNOWS")
        self.g.add_edge("b", "c", "KNOWS")
        self.g.add_edge("a", "d", "LIKES")

    def test_traverse_reaches_all(self):
        ids = {n["id"] for n in self.g.traverse("a", depth=10)}
        self.assertEqual(ids, {"a", "b", "c", "d"})

    def test_traverse_relationship_filter(self):
        ids = {n["id"] for n in self.g.traverse("a", relationship="KNOWS", depth=10)}
        self.assertEqual(ids, {"a", "b", "c"})

    def test_traverse_depth_limit(self):
        ids = {n["id"] for n in self.g.traverse("a", depth=1)}
        self.assertEqual(ids, {"a", "b", "d"})

    def test_traverse_defaults_to_one_hop_as_the_route_does(self):
        # eDB#286: the store walked 10 hops by default, POST /graph/traverse 1.
        ids = {n["id"] for n in self.g.traverse("a")}
        self.assertEqual(ids, {"a", "b", "d"})

    def test_traverse_rejects_a_depth_below_one_or_not_an_int(self):
        for depth in (0, -1):
            with (
                self.subTest(depth=depth),
                self.assertRaisesRegex(ValueError, "depth must be at least 1, not -?[0-9]+$"),
            ):
                self.g.traverse("a", depth=depth)
        for kwargs in ({"depth": True}, {"depth": "2"}, {"depth": 2.0}, {"depth": None}):
            with (
                self.subTest(**kwargs),
                self.assertRaisesRegex(TypeError, "depth must be an int"),
            ):
                self.g.traverse("a", **kwargs)

    def test_shortest_path(self):
        self.assertEqual(self.g.shortest_path("a", "c"), ["a", "b", "c"])

    def test_shortest_path_self(self):
        self.assertEqual(self.g.shortest_path("a", "a"), ["a"])

    def test_shortest_path_with_an_end_that_does_not_exist_is_none(self):
        # eDB#312: shortest_path("zz", "zz") was ["zz"] for a node that does not exist.
        for src, dst in (("a", "zz"), ("zz", "a"), ("zz", "zz")):
            with self.subTest(src=src, dst=dst):
                self.assertIsNone(self.g.shortest_path(src, dst))

    def test_shortest_path_unreachable(self):
        self.g.add_node("N", node_id="z")
        self.assertIsNone(self.g.shortest_path("a", "z"))




class TestGraphNodeLabelIndex(unittest.TestCase):
    # eDB#218: _graph_nodes had no index on label, so GET /graph/nodes?label=
    # scanned every node (EXPLAIN QUERY PLAN reported SCAN _graph_nodes).

    def setUp(self):
        self.g = GraphStore(StorageEngine(":memory:"))

    def test_label_index_exists_on_the_right_table_and_column(self):
        rows = self.g._e.fetchall(
            "SELECT name, tbl_name FROM sqlite_master "
            "WHERE type = 'index' AND name = 'idx_graph_nodes_label'"
        )
        self.assertEqual(
            [(row["name"], row["tbl_name"]) for row in rows],
            [("idx_graph_nodes_label", "_graph_nodes")],
        )
        columns = self.g._e.fetchall("PRAGMA index_info('idx_graph_nodes_label')")
        self.assertEqual([row[2] for row in columns], ["label"])

    def test_labelled_query_plan_uses_the_label_index(self):
        # Unforced plan for the SQL find_nodes() actually runs: no INDEXED BY,
        # because forcing the index would pass even if SQLite's own plan still
        # scanned the table, which is the regression eDB#218 is about. Needs
        # enough rows, and a selective label, for the planner to prefer it.
        for i in range(2000):
            self.g.add_node("Person" if i % 50 else "Rare", node_id=f"n{i}")
        plan = self.g._e.fetchall(
            "EXPLAIN QUERY PLAN SELECT * FROM _graph_nodes WHERE label = ? "
            "ORDER BY rowid LIMIT ? OFFSET ?",
            ("Rare", 100, 0),
        )
        details = " ".join(row[3] for row in plan)
        self.assertIn("USING INDEX idx_graph_nodes_label", details)
        self.assertNotIn("SCAN _graph_nodes", details)

    def test_index_changes_no_results(self):
        self.g.add_node("Person", node_id="a")
        self.g.add_node("Person", node_id="b")
        self.g.add_node("Place", node_id="c")
        self.assertEqual(
            [n["id"] for n in self.g.find_nodes("Person")], ["a", "b"]
        )

if __name__ == "__main__":
    unittest.main()


class TestDeleteNodeIsOneTransaction(unittest.TestCase):
    """delete_node() deletes the edges and the node together (eDB#312)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.engine = StorageEngine(os.path.join(self.dir.name, "g.db"))
        self.g = GraphStore(self.engine)
        self.g.add_node("N", node_id="a")
        self.g.add_node("N", node_id="b")

    def tearDown(self):
        self.engine.close()
        self.dir.cleanup()

    def test_an_edge_added_while_its_node_is_deleted_is_refused(self):
        # Pause delete_node() between its two deletes, and add an edge to the
        # node from another thread in that window. Before, the edge was written
        # and then left pointing at a deleted node.
        edges_deleted = threading.Event()
        deleter = threading.current_thread()
        real_execute = StorageEngine.execute

        def execute(engine, sql, params=()):
            cur = real_execute(engine, sql, params)
            if threading.current_thread() is deleter and sql.startswith("DELETE FROM _graph_edges"):
                edges_deleted.set()
                time.sleep(0.3)  # the other thread's add_edge() runs now
            return cur

        outcome = []

        def add_edge():
            edges_deleted.wait(5)
            try:
                self.g.add_edge("a", "b", "KNOWS")
                outcome.append("added")
            except ValueError as e:
                outcome.append(str(e))

        other = threading.Thread(target=add_edge)
        other.start()
        with mock.patch.object(StorageEngine, "execute", execute):
            self.assertTrue(self.g.delete_node("b"))
        other.join(10)
        self.assertEqual(outcome, ["target node 'b' does not exist"])
        self.assertEqual(self.g.edge_count(), 0)

    def test_an_interrupted_delete_undoes_the_edge_sweep(self):
        # Interrupted after the edges are deleted and before the node is: the
        # transaction rolls back, so the edge is still there, and the
        # connection is not left in it (eDB#267).
        self.g.add_edge("a", "b", "KNOWS")
        real_execute = StorageEngine.execute

        def execute(engine, sql, params=()):
            cur = real_execute(engine, sql, params)
            if sql.startswith("DELETE FROM _graph_edges"):
                raise KeyboardInterrupt
            return cur

        with (
            mock.patch.object(StorageEngine, "execute", execute),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.g.delete_node("b")
        self.assertIsNotNone(self.g.get_node("b"))
        self.assertEqual(self.g.edge_count(), 1)
        self.assertFalse(self.engine.conn.in_transaction)

    def test_inside_a_transaction_it_is_part_of_the_callers(self):
        from edb.core.database import Database

        db = Database(os.path.join(self.dir.name, "d.db"))
        db.graph.add_node("N", node_id="a")
        db.graph.add_node("N", node_id="b")
        db.graph.add_edge("a", "b", "KNOWS")
        with self.assertRaises(RuntimeError), db.transaction():
            self.assertTrue(db.graph.delete_node("b"))
            raise RuntimeError("abort")
        self.assertIsNotNone(db.graph.get_node("b"))
        self.assertEqual(db.graph.edge_count(), 1)
        with db.transaction():
            db.graph.delete_node("b")
        self.assertIsNone(db.graph.get_node("b"))
        self.assertEqual(db.graph.edge_count(), 0)
        db.close()
