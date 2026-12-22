"""add_edge() stores a finite number as the weight, or raises."""

import pytest

from edb.core.database import Database


@pytest.fixture
def graph():
    with Database(":memory:") as db:
        db.graph.add_node("n", node_id="a")
        db.graph.add_node("n", node_id="b")
        yield db.graph


@pytest.mark.parametrize(
    ("weight", "error"),
    [("abc", TypeError), (True, TypeError), (None, TypeError)]
    + [(float(text), ValueError) for text in ("nan", "inf", "-inf")],
)
def test_a_weight_that_is_not_a_finite_number_is_refused(graph, weight, error):
    with pytest.raises(error, match="weight must be"):
        graph.add_edge("a", "b", "r", weight=weight)
    assert graph.edge_count() == 0


@pytest.mark.parametrize("weight", [0, -1.5, 3, 2.25])
def test_a_finite_number_is_stored(graph, weight):
    graph.add_edge("a", "b", "r", weight=weight)
    assert graph.get_edges("a")[0]["weight"] == weight
