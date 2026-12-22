"""execute_raw() never reports a negative number of affected rows."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize(
    ("sql", "affected"),
    [
        ("SELECT * FROM t", 0),
        ("CREATE TABLE u (id INTEGER)", 0),
        ("PRAGMA user_version", 0),
        ("INSERT INTO t VALUES (3)", 1),
        ("UPDATE t SET id = id + 10", 2),
        ("DELETE FROM t WHERE id = 99", 0),
    ],
)
def test_affected_rows(sql, affected):
    with Database(":memory:") as db:
        db.sql.execute_raw("CREATE TABLE t (id INTEGER)")
        db.sql.execute_raw("INSERT INTO t VALUES (1), (2)")
        assert db.sql.execute_raw(sql).affected_rows == affected
