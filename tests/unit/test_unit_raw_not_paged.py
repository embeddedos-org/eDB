"""A raw SQL query returns every row its SQL produces; limit and offset do not page it (eDB#353).

eDB does not rewrite SQL text it did not write, so paging a raw query would mean
guessing where its LIMIT goes. The model documents this, and these tests pin it.
"""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    database = Database(":memory:")
    database.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, n INT)")
    for i in range(5):
        database.sql.insert("items", {"id": i, "n": i})
    yield database
    database.close()


def test_a_raw_query_returns_every_row_even_with_a_limit(db):
    query = QueryParser().parse(
        {
            "type": "sql",
            "action": "raw",
            "raw_sql": "SELECT n FROM items ORDER BY n",
            "limit": 2,
            "offset": 1,
        }
    )
    result = QueryPlanner(db).execute(query)
    assert result.success is True
    assert [r["n"] for r in result.data] == [0, 1, 2, 3, 4]


def test_a_select_with_the_same_limit_is_paged(db):
    query = QueryParser().parse(
        {
            "type": "sql",
            "action": "select",
            "table": "items",
            "order_by": "n",
            "limit": 2,
            "offset": 1,
        }
    )
    result = QueryPlanner(db).execute(query)
    assert [r["n"] for r in result.data] == [1, 2]
