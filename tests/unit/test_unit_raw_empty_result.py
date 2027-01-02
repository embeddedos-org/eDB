"""A raw query that returns rows returns a list, also when it is empty."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.mark.parametrize(
    ("sql", "data"),
    [
        ("SELECT 1 AS n WHERE 0", []),
        ("SELECT 1 AS n", [{"n": 1}]),
        ("CREATE TABLE u (v)", None),
        ("INSERT INTO t VALUES (1)", None),
    ],
)
def test_data(sql, data):
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE t (v)")
        query = QueryParser().parse({"type": "sql", "action": "raw", "raw_sql": sql})
        assert QueryPlanner(db).execute(query).data == data
