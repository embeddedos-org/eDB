"""A kv count applies its prefix, as a kv list does."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    with Database(":memory:") as database:
        yield database


@pytest.mark.parametrize("prefix", ["", "a:", "a", "A:", "a_", "\U0010ffff", "zz"])
def test_count_agrees_with_list_keys(db, prefix):
    db.kv.set_many({"a:1": 1, "a:2": 1, "b:1": 1, "aXb": 1, "\U0010ffff1": 1})
    db.kv.set("a:dead", 1, ttl=-1)
    assert db.kv.count(prefix) == len(db.kv.list_keys(prefix))


def test_query_layer(db):
    db.kv.set_many({"a:1": 1, "a:2": 1, "b:1": 1})

    def count(**extra):
        query = QueryParser().parse({"type": "kv", "action": "count", **extra})
        return QueryPlanner(db).execute(query).row_count

    assert count(prefix="a:") == 2
    assert count() == count(prefix=None) == 3
