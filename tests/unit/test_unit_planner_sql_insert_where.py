# SPDX-License-Identifier: MIT
"""A SQL insert with a where condition is refused.

The planner ignored 'where' on insert, so
{"action": "insert", "data": {"age": 37}, "where": {"name": "Ada"}} added a
new row with name NULL instead of changing Ada's row or being refused.
"""

from collections.abc import Generator

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def setup() -> Generator:
    db = Database(":memory:")
    db.sql.execute_raw("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, age INTEGER)")
    db.sql.insert("users", {"name": "Ada", "age": 36})
    planner, parse = QueryPlanner(db), QueryParser().parse
    yield db, lambda body: planner.execute(parse(body))
    db.close()


def test_insert_with_where_is_refused_and_writes_nothing(setup) -> None:
    db, run = setup
    r = run(
        {
            "type": "sql",
            "action": "insert",
            "table": "users",
            "data": {"age": 37},
            "where": {"name": "Ada"},
        }
    )
    assert r.success is False
    assert r.error == "Insert does not take 'where'; use update"
    assert db.sql.select("users").rows == [{"id": 1, "name": "Ada", "age": 36}]


def test_insert_without_where_still_inserts(setup) -> None:
    db, run = setup
    r = run({"type": "sql", "action": "insert", "table": "users", "data": {"name": "Bo", "age": 5}})
    assert r.success is True
    assert len(db.sql.select("users").rows) == 2
