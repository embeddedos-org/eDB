"""execute_raw() reports the id of a row it inserted, and 0 otherwise."""

import pytest

from edb.core.database import Database


@pytest.fixture
def sql():
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT UNIQUE)")
        db.sql.execute_raw("INSERT INTO t (id, v) VALUES (41, 'z')")
        yield db.sql


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO t (v) VALUES ('a')",
        "  insert into t (v) values ('a')",
        "-- note\n/* more */ REPLACE INTO t (v) VALUES ('a')",
        "INSERT INTO t (v) VALUES ('a') RETURNING id",
    ],
)
def test_an_insert_reports_its_id(sql, statement):
    result = sql.execute_raw(statement)
    assert (result.last_insert_id, result.last_row_id) == (42, 42)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1",
        "UPDATE t SET v = 'b'",
        "DELETE FROM t",
        "INSERT OR IGNORE INTO t (v) VALUES ('z')",
    ],
)
def test_a_statement_that_inserts_nothing_reports_0(sql, statement):
    assert sql.execute_raw(statement).last_insert_id == 0
