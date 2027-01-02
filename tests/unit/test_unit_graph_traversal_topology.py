"""GraphStore traverse() and shortest_path() on graphs with real shape.

The existing tests walk one small acyclic graph. These cover the shapes that
break a BFS: cycles, self-loops, parallel edges, diamonds (a node reachable
two ways), edges pointing the wrong way, a relationship filter that has to hold
at every hop, and a depth that has to stop exactly where asked. shortest_path()
is checked to count hops (not weights), to follow edge direction, and to
follow every relationship.
"""

from __future__ import annotations

import itertools

import pytest

from edb.core.engine import StorageEngine
from edb.core.graph import GraphStore


@pytest.fixture
def g() -> GraphStore:
    return GraphStore(StorageEngine(":memory:"))


def _nodes(g: GraphStore, *ids: str) -> None:
    for nid in ids:
        g.add_node("N", node_id=nid)


def _ids(nodes: list[dict]) -> list[str]:
    return [n["id"] for n in nodes]


def _levels(nodes: list[dict], *levels: set[str]) -> None:
    """Assert `nodes` lists each level's ids, in level order, any order within one."""
    ids = _ids(nodes)
    assert len(ids) == sum(len(level) for level in levels)
    pos = 0
    for level in levels:
        assert set(ids[pos : pos + len(level)]) == level
        pos += len(level)


# ── traverse() ───────────────────────────────────────────────────────────────


def test_traverse_terminates_on_a_cycle_and_lists_each_node_once(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c")
    g.add_edge("a", "b", "R")
    g.add_edge("b", "c", "R")
    g.add_edge("c", "a", "R")
    assert _ids(g.traverse("a", depth=50)) == ["a", "b", "c"]


def test_traverse_ignores_a_self_loop(g: GraphStore) -> None:
    _nodes(g, "a", "b")
    g.add_edge("a", "a", "R")
    g.add_edge("a", "b", "R")
    assert _ids(g.traverse("a", depth=5)) == ["a", "b"]


def test_traverse_lists_a_node_reached_by_parallel_edges_once(g: GraphStore) -> None:
    _nodes(g, "a", "b")
    g.add_edge("a", "b", "R")
    g.add_edge("a", "b", "R")
    g.add_edge("a", "b", "OTHER")
    assert _ids(g.traverse("a")) == ["a", "b"]


def test_traverse_lists_a_diamond_tip_once_at_its_nearest_depth(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c", "d", "e")
    g.add_edge("a", "b", "R")
    g.add_edge("a", "c", "R")
    g.add_edge("b", "d", "R")
    g.add_edge("c", "d", "R")
    g.add_edge("d", "e", "R")
    _levels(g.traverse("a", depth=3), {"a"}, {"b", "c"}, {"d"}, {"e"})


def test_traverse_returns_nodes_in_breadth_first_order(g: GraphStore) -> None:
    # A depth-first walk would list a's first child's subtree before its
    # second child.
    _nodes(g, "a", "b", "c", "b1", "b2", "c1")
    g.add_edge("a", "b", "R")
    g.add_edge("a", "c", "R")
    g.add_edge("b", "b1", "R")
    g.add_edge("b1", "b2", "R")
    g.add_edge("c", "c1", "R")
    _levels(g.traverse("a", depth=3), {"a"}, {"b", "c"}, {"b1", "c1"}, {"b2"})


@pytest.mark.parametrize(
    ("depth", "expected"),
    [
        (1, ["n0", "n1"]),
        (2, ["n0", "n1", "n2"]),
        (4, ["n0", "n1", "n2", "n3", "n4"]),
        (5, ["n0", "n1", "n2", "n3", "n4", "n5"]),
        (100, ["n0", "n1", "n2", "n3", "n4", "n5"]),
    ],
)
def test_traverse_stops_at_exactly_the_requested_depth(
    g: GraphStore, depth: int, expected: list[str]
) -> None:
    chain = [f"n{i}" for i in range(6)]
    _nodes(g, *chain)
    for src, dst in itertools.pairwise(chain):
        g.add_edge(src, dst, "NEXT")
    assert _ids(g.traverse("n0", depth=depth)) == expected


def test_traverse_follows_outgoing_edges_only(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c")
    g.add_edge("a", "b", "R")
    g.add_edge("b", "c", "R")
    assert _ids(g.traverse("c", depth=10)) == ["c"]
    assert _ids(g.traverse("b", depth=10)) == ["b", "c"]


def test_traverse_relationship_filter_applies_at_every_hop(g: GraphStore) -> None:
    # c is reachable from a only through a LIKES edge, so a KNOWS walk stops
    # at b even though c -> d is KNOWS again.
    _nodes(g, "a", "b", "c", "d")
    g.add_edge("a", "b", "KNOWS")
    g.add_edge("b", "c", "LIKES")
    g.add_edge("c", "d", "KNOWS")
    assert _ids(g.traverse("a", relationship="KNOWS", depth=10)) == ["a", "b"]
    assert _ids(g.traverse("a", depth=10)) == ["a", "b", "c", "d"]


def test_traverse_with_an_unmatched_relationship_returns_the_start_alone(g: GraphStore) -> None:
    _nodes(g, "a", "b")
    g.add_edge("a", "b", "KNOWS")
    assert _ids(g.traverse("a", relationship="knows", depth=3)) == ["a"]


def test_traverse_returns_full_node_dicts(g: GraphStore) -> None:
    g.add_node("Person", {"name": "Ada"}, node_id="a")
    g.add_node("City", {"name": "Zürich"}, node_id="b")
    g.add_edge("a", "b", "LIVES_IN")
    assert g.traverse("a") == [
        {"id": "a", "label": "Person", "properties": {"name": "Ada"}},
        {"id": "b", "label": "City", "properties": {"name": "Zürich"}},
    ]


# ── shortest_path() ──────────────────────────────────────────────────────────


def test_shortest_path_counts_hops_not_weights(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c")
    g.add_edge("a", "b", "R", weight=0.1)
    g.add_edge("b", "c", "R", weight=0.1)
    g.add_edge("a", "c", "R", weight=1000.0)
    assert g.shortest_path("a", "c") == ["a", "c"]


def test_shortest_path_prefers_the_short_branch_over_one_explored_later(g: GraphStore) -> None:
    # s has two branches: via a it is one more hop to t, via b three more.
    # A depth-first search that takes the newest branch first finds the long
    # way through b; breadth-first finds s -> a -> t.
    _nodes(g, "s", "a", "b", "c", "d", "t")
    g.add_edge("s", "a", "R")
    g.add_edge("s", "b", "R")
    g.add_edge("b", "c", "R")
    g.add_edge("c", "d", "R")
    g.add_edge("d", "t", "R")
    g.add_edge("a", "t", "R")
    assert g.shortest_path("s", "t") == ["s", "a", "t"]


def test_shortest_path_follows_edge_direction(g: GraphStore) -> None:
    _nodes(g, "a", "b")
    g.add_edge("a", "b", "R")
    assert g.shortest_path("a", "b") == ["a", "b"]
    assert g.shortest_path("b", "a") is None


def test_shortest_path_follows_any_relationship(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c")
    g.add_edge("a", "b", "KNOWS")
    g.add_edge("b", "c", "WORKS_WITH")
    assert g.shortest_path("a", "c") == ["a", "b", "c"]


def test_shortest_path_through_a_cycle_takes_the_short_way(g: GraphStore) -> None:
    ring = ["r0", "r1", "r2", "r3", "r4"]
    _nodes(g, *ring)
    for i, nid in enumerate(ring):
        g.add_edge(nid, ring[(i + 1) % len(ring)], "R")
    g.add_edge("r0", "r3", "SHORTCUT")
    assert g.shortest_path("r0", "r4") == ["r0", "r3", "r4"]
    assert g.shortest_path("r4", "r2") == ["r4", "r0", "r1", "r2"]


def test_shortest_path_reroutes_when_an_edge_or_node_is_deleted(g: GraphStore) -> None:
    _nodes(g, "a", "b", "c", "d")
    short = g.add_edge("a", "d", "R")
    g.add_edge("a", "b", "R")
    g.add_edge("b", "c", "R")
    g.add_edge("c", "d", "R")
    assert g.shortest_path("a", "d") == ["a", "d"]
    assert g.delete_edge(short["id"]) is True
    assert g.shortest_path("a", "d") == ["a", "b", "c", "d"]
    assert g.delete_node("c") is True
    assert g.shortest_path("a", "d") is None


def test_shortest_path_to_itself_with_a_self_loop_is_the_node_alone(g: GraphStore) -> None:
    _nodes(g, "a")
    g.add_edge("a", "a", "R")
    assert g.shortest_path("a", "a") == ["a"]
