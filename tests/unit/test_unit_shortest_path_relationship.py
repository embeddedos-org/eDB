"""shortest_path() can follow one type of edge only."""

import pytest

from edb.core.database import Database


@pytest.fixture
def graph():
    with Database(":memory:") as db:
        for node in ("ada", "bob", "eve", "paris"):
            db.graph.add_node("L", node_id=node)
        db.graph.add_edge("ada", "paris", "LIVES_IN")
        db.graph.add_edge("paris", "eve", "HOME_OF")
        db.graph.add_edge("ada", "bob", "KNOWS")
        db.graph.add_edge("bob", "ada", "KNOWS")
        db.graph.add_edge("bob", "eve", "KNOWS")
        yield db.graph


def test_only_edges_of_the_type_are_followed(graph):
    assert graph.shortest_path("ada", "eve", "KNOWS") == ["ada", "bob", "eve"]
    assert graph.shortest_path("ada", "eve", relationship="LIVES_IN") is None
    assert graph.shortest_path("ada", "eve", "") is None
    assert graph.shortest_path("ada", "ada", "KNOWS") == ["ada"]


def test_without_it_every_edge_counts(graph):
    graph.add_edge("ada", "eve", "WROTE_TO")
    assert graph.shortest_path("ada", "eve") == ["ada", "eve"]
