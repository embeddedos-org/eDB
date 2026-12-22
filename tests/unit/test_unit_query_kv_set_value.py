"""A kv set names its value; a missing one is not null."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParseError, QueryParser
from edb.query.planner import QueryPlanner


def test_a_missing_value_is_refused():
    with pytest.raises(QueryParseError, match="requires a 'value'"):
        QueryParser().parse({"type": "kv", "action": "set", "key": "k"})


def test_null_is_still_a_value():
    with Database(":memory:") as db:
        query = QueryParser().parse({"type": "kv", "action": "set", "key": "k", "value": None})
        assert QueryPlanner(db).execute(query).success
        assert db.kv.exists("k") and db.kv.get("k") is None


def test_other_actions_need_no_value():
    assert QueryParser().parse({"type": "kv", "action": "get", "key": "k"}).kv.key == "k"
