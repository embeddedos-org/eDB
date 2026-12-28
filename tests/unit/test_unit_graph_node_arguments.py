"""add_node() refuses arguments it could not store as they are."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((None,), "label must be a str, not NoneType"),
        ((5,), "label must be a str, not int"),
        (("L", None, 6), "node_id must be a str or None, not int"),
        (("L", [1]), "properties must be a dict or None, not list"),
        (("L", []), "properties must be a dict or None, not list"),
    ],
)
def test_wrong_types_are_refused(args, message):
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match=message):
            db.graph.add_node(*args)
        assert db.graph.node_count() == 0


def test_the_returned_node_is_the_stored_one():
    with Database(":memory:") as db:
        node = db.graph.add_node("", {"a": 1}, "n")
        assert db.graph.get_node("n") == node
