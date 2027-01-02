"""GraphStore node and edge data: what is stored, listed and deleted.

Covers what the existing tests leave out: edge weights and properties as
get_edges() reads them back, self-loops and parallel edges in every
direction, exactly which edges delete_node() and delete_edge() remove, and
that re-adding a node replaces its label and properties without duplicating
it or resurrecting edges it had before it was deleted.
"""

from __future__ import annotations

import pytest

from edb.core.engine import StorageEngine
from edb.core.graph import GraphStore


@pytest.fixture
def g() -> GraphStore:
    store = GraphStore(StorageEngine(":memory:"))
    for nid in ("a", "b", "c", "d"):
        store.add_node("N", node_id=nid)
    return store


def _pairs(edges: list[dict]) -> set[tuple[str, str, str]]:
    return {(e["source_id"], e["target_id"], e["relationship"]) for e in edges}


def test_get_edges_reads_back_what_add_edge_returned(g: GraphStore) -> None:
    props = {"since": 2020, "note": "Zürich ☕", "tags": ["x", "y"], "meta": {"ok": True}}
    added = g.add_edge("a", "b", "KNOWS", props, weight=2.5)
    assert g.get_edges("a", direction="out") == [added]
    assert added["properties"] == props
    assert added["weight"] == 2.5


def test_an_edge_without_properties_or_weight_gets_the_defaults(g: GraphStore) -> None:
    added = g.add_edge("a", "b", "KNOWS")
    assert added["properties"] == {}
    assert added["weight"] == 1.0
    [stored] = g.get_edges("b", direction="in")
    assert stored["properties"] == {}
    assert stored["weight"] == 1.0
    assert isinstance(stored["weight"], float)


@pytest.mark.parametrize("weight", [0.0, -3.25, 1e-9, 1e300])
def test_edge_weights_round_trip(g: GraphStore, weight: float) -> None:
    g.add_edge("a", "b", "R", weight=weight)
    [stored] = g.get_edges("a", direction="out")
    assert stored["weight"] == weight


def test_a_self_loop_is_listed_once_in_every_direction(g: GraphStore) -> None:
    loop = g.add_edge("a", "a", "SELF")
    for direction in ("out", "in", "both"):
        assert g.get_edges("a", direction=direction) == [loop], direction


def test_parallel_edges_get_distinct_ids_and_are_all_listed(g: GraphStore) -> None:
    e1 = g.add_edge("a", "b", "KNOWS", {"n": 1})
    e2 = g.add_edge("a", "b", "KNOWS", {"n": 2})
    assert e1["id"] != e2["id"]
    out = g.get_edges("a", direction="out")
    assert sorted(e["properties"]["n"] for e in out) == [1, 2]
    assert g.edge_count() == 2


def test_delete_edge_removes_only_that_edge(g: GraphStore) -> None:
    e1 = g.add_edge("a", "b", "KNOWS")
    e2 = g.add_edge("a", "b", "KNOWS")
    assert g.delete_edge(e1["id"]) is True
    assert g.get_edges("a", direction="out") == [e2]
    assert g.get_node("a") is not None
    assert g.get_node("b") is not None
    assert g.delete_edge(e1["id"]) is False
    assert g.edge_count() == 1


def test_delete_node_removes_its_in_and_out_edges_and_no_others(g: GraphStore) -> None:
    g.add_edge("a", "b", "R")  # into b
    g.add_edge("b", "c", "R")  # out of b
    g.add_edge("b", "b", "R")  # self-loop on b
    g.add_edge("c", "a", "R")
    g.add_edge("d", "c", "R")
    assert g.delete_node("b") is True
    assert g.edge_count() == 2
    assert _pairs(g.get_edges("c", direction="both")) == {("c", "a", "R"), ("d", "c", "R")}
    assert [n["id"] for n in g.find_nodes()] == ["a", "c", "d"]


def test_a_re_added_node_does_not_get_its_old_edges_back(g: GraphStore) -> None:
    g.add_edge("a", "b", "R")
    g.add_edge("b", "c", "R")
    g.delete_node("b")
    g.add_node("N", node_id="b")
    assert g.get_edges("b", direction="both") == []
    assert [n["id"] for n in g.traverse("a")] == ["a"]
    assert g.shortest_path("a", "c") is None


def test_re_adding_a_node_replaces_label_and_properties_without_a_duplicate(
    g: GraphStore,
) -> None:
    g.add_node("Person", {"name": "Ada", "age": 36}, node_id="p")
    g.add_node("Admin", {"name": "Ada L."}, node_id="p")
    assert g.get_node("p") == {"id": "p", "label": "Admin", "properties": {"name": "Ada L."}}
    assert g.node_count() == 5
    assert g.find_nodes("Person") == []


def test_re_adding_a_node_without_properties_clears_them(g: GraphStore) -> None:
    g.add_node("Person", {"name": "Ada"}, node_id="p")
    g.add_node("Person", node_id="p")
    assert g.get_node("p") == {"id": "p", "label": "Person", "properties": {}}


def test_re_adding_a_node_keeps_its_edges(g: GraphStore) -> None:
    edge = g.add_edge("a", "b", "R")
    g.add_node("Renamed", {"v": 1}, node_id="b")
    assert g.get_edges("b", direction="in") == [edge]


def test_labels_and_relationships_match_exactly(g: GraphStore) -> None:
    g.add_node("Person", node_id="p1")
    g.add_node("person", node_id="p2")
    g.add_node("Persön", node_id="p3")
    assert [n["id"] for n in g.find_nodes("Person")] == ["p1"]
    assert [n["id"] for n in g.find_nodes("Persön")] == ["p3"]
    g.add_edge("a", "b", "KNOWS")
    g.add_edge("a", "c", "knows")
    assert _pairs(g.get_edges("a", relationship="knows")) == {("a", "c", "knows")}


def test_unicode_node_ids_and_properties_round_trip(g: GraphStore) -> None:
    g.add_node("Städte", {"név": "Zürich", "emoji": "\U0001f3d4"}, node_id="ノード/1")
    g.add_edge("a", "ノード/1", "訪問")
    assert g.get_node("ノード/1") == {
        "id": "ノード/1",
        "label": "Städte",
        "properties": {"név": "Zürich", "emoji": "\U0001f3d4"},
    }
    assert g.shortest_path("a", "ノード/1") == ["a", "ノード/1"]


def test_get_edges_for_a_node_without_edges_is_empty(g: GraphStore) -> None:
    g.add_edge("a", "b", "R")
    for direction in ("out", "in", "both"):
        assert g.get_edges("d", direction=direction) == []
    assert g.get_edges("a", direction="in") == []
    assert g.get_edges("b", direction="out") == []
