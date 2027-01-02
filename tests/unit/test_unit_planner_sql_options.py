"""SQL queries with columns, where and order_by, parsed and run by QueryPlanner.

test_unit_query.py runs each SQL action once, mostly with one row and no
options. These check the options a select, update and delete pass to the
store against an in-memory Database: the column list, a where of several
conditions or a null, an ordered page, conditions that match nothing, and that
a bad column or ORDER BY is reported in the result and changes nothing.
"""

from typing import Any

import pytest

from edb.core.database import Database
from edb.query.models import UnifiedQueryResult
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner

PEOPLE = [
    {"id": 1, "name": "Ada", "city": "London", "age": 36},
    {"id": 2, "name": "Bob", "city": "Paris", "age": 36},
    {"id": 3, "name": "Cy", "city": "London", "age": 41},
    {"id": 4, "name": "Dee", "city": None, "age": 29},
]


@pytest.fixture
def db():
    database = Database(":memory:")
    database.sql.execute_raw(
        "CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,"
        " city TEXT, age INTEGER)"
    )
    database.sql.insert_many("people", PEOPLE)
    yield database
    database.close()


def run(db: Database, **body: Any) -> UnifiedQueryResult:
    return QueryPlanner(db).execute(QueryParser().parse({"type": "sql", **body}))


def names(db: Database) -> list[str]:
    return [row["name"] for row in db.sql.select("people", order_by="id").rows]


def test_select_returns_only_the_named_columns_in_their_order(db):
    r = run(db, action="select", table="people", columns=["name", "id"], order_by="id", limit=2)
    assert r.success, r.error
    assert r.data == [{"name": "Ada", "id": 1}, {"name": "Bob", "id": 2}]
    assert r.metadata["columns"] == ["name", "id"]


def test_select_where_with_several_conditions_matches_all_of_them(db):
    r = run(db, action="select", table="people", where={"city": "London", "age": 36})
    assert r.success, r.error
    assert [row["name"] for row in r.data] == ["Ada"]


def test_select_where_null_matches_the_rows_holding_null(db):
    r = run(db, action="select", table="people", where={"city": None})
    assert r.success, r.error
    assert [row["name"] for row in r.data] == ["Dee"]


def test_order_by_descending_pages_in_that_order(db):
    first = run(db, action="select", table="people", order_by="age DESC", limit=1)
    assert [row["name"] for row in first.data] == ["Cy"]
    assert first.metadata["truncated"] is True
    last = run(db, action="select", table="people", order_by="age desc", limit=2, offset=3)
    assert [row["name"] for row in last.data] == ["Dee"]
    assert last.metadata == {
        "columns": ["id", "name", "city", "age"],
        "limit": 2,
        "offset": 3,
        "truncated": False,
    }


@pytest.mark.parametrize(
    "order_by, error",
    [
        ("name; DROP TABLE people", "Invalid SQL ORDER BY clause: 'name; DROP TABLE people'"),
        ("name DESC, id", "Invalid SQL ORDER BY clause: 'name DESC, id'"),
        ("name sideways", "Invalid SQL ORDER BY clause: 'name sideways'"),
        ("1", "Invalid SQL identifier: '1'"),
    ],
)
def test_an_order_by_that_is_not_a_column_and_direction_is_an_error_result(db, order_by, error):
    r = run(db, action="select", table="people", order_by=order_by)
    assert (r.success, r.error) == (False, error)
    assert names(db) == ["Ada", "Bob", "Cy", "Dee"]


def test_a_where_column_that_is_not_an_identifier_changes_nothing(db):
    r = run(db, action="delete", table="people", where={"1=1 OR id": 1})
    assert r.success is False
    assert r.error == "Invalid SQL identifier: '1=1 OR id'"
    assert names(db) == ["Ada", "Bob", "Cy", "Dee"]


def test_an_update_whose_where_matches_nothing_changes_nothing(db):
    r = run(db, action="update", table="people", data={"city": "Rome"}, where={"name": "Zed"})
    assert (r.success, r.row_count) == (True, 0)
    assert db.sql.count("people", {"city": "Rome"}) == 0


def test_an_update_changes_only_the_rows_every_condition_matches(db):
    r = run(db, action="update", table="people", data={"city": "Oslo"}, where={"age": 36, "id": 2})
    assert (r.success, r.row_count) == (True, 1)
    cities = {row["name"]: row["city"] for row in db.sql.select("people").rows}
    assert cities == {"Ada": "London", "Bob": "Oslo", "Cy": "London", "Dee": None}


def test_a_delete_whose_where_matches_nothing_deletes_nothing(db):
    r = run(db, action="delete", table="people", where={"age": 99})
    assert (r.success, r.row_count) == (True, 0)
    assert names(db) == ["Ada", "Bob", "Cy", "Dee"]


def test_a_delete_reports_how_many_rows_it_removed(db):
    r = run(db, action="delete", table="people", where={"age": 36})
    assert (r.success, r.row_count) == (True, 2)
    assert names(db) == ["Cy", "Dee"]


def test_an_insert_without_an_id_reports_the_id_sqlite_assigned(db):
    r = run(db, action="insert", table="people", data={"name": "Eve", "age": 22})
    assert r.success, r.error
    assert (r.data, r.row_count) == ({"last_row_id": 5}, 1)
    assert db.sql.select("people", where={"id": 5}).rows[0]["name"] == "Eve"


@pytest.mark.parametrize(
    "data",
    [{"id": 1, "name": "Copy"}, {"name": "Ada"}, {"age": 50}],
    ids=["duplicate-primary-key", "duplicate-unique", "missing-not-null"],
)
def test_an_insert_a_constraint_refuses_is_an_error_result_and_stores_nothing(db, data):
    r = run(db, action="insert", table="people", data=data)
    assert r.success is False
    assert "constraint failed" in r.error
    assert db.sql.count("people") == 4


def test_non_ascii_values_round_trip_through_insert_and_where(db):
    run(db, action="insert", table="people", data={"name": "Zoë Ñúñez", "city": "Zürich"})
    r = run(db, action="select", table="people", columns=["name"], where={"city": "Zürich"})
    assert r.data == [{"name": "Zoë Ñúñez"}]
