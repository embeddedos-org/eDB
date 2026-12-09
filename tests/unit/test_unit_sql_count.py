"""RelationalStore.count() and the query engine's SQL count action (eDB#384)."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    database = Database(":memory:")
    database.sql.execute_raw("CREATE TABLE users (id INTEGER PRIMARY KEY, age INTEGER)")
    for i, age in [(1, 30), (2, 25), (3, 30)]:
        database.sql.insert("users", {"id": i, "age": age})
    yield database
    database.close()


def test_count_counts_every_row_or_the_matching_ones(db):
    assert db.sql.count("users") == 3
    assert db.sql.count("users", where={"age": 30}) == 2
    assert db.sql.count("users", where={"age": 99}) == 0


def test_count_refuses_a_name_that_is_not_an_identifier(db):
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        db.sql.count("users; DROP TABLE users")


def _run(db, query):
    return QueryPlanner(db).execute(QueryParser().parse(query))


def test_the_sql_count_action_has_the_document_count_shape(db):
    result = _run(db, {"type": "sql", "action": "count", "table": "users"})
    # row_count is the count too, as for a document or key-value count.
    assert (result.success, result.data, result.row_count) == (True, {"count": 3}, 3)
    result = _run(db, {"type": "sql", "action": "count", "table": "users", "where": {"age": 25}})
    assert result.data == {"count": 1}


def test_a_count_of_a_missing_table_is_an_error_result(db):
    result = _run(db, {"type": "sql", "action": "count", "table": "nosuch"})
    assert result.success is False
    assert result.error == "no such table: nosuch"
