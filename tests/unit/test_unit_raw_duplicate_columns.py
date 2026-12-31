"""Two columns of one name are both returned by a raw query."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize(
    ("sql", "row"),
    [
        ("SELECT 1 AS id, 2 AS id, 3 AS id", {"id": 1, "id:1": 2, "id:2": 3}),
        ("SELECT 1 AS id, 2 AS id, 3 AS 'id:1'", {"id": 1, "id:2": 2, "id:1": 3}),
        ("SELECT 1 AS a, 2 AS b", {"a": 1, "b": 2}),
    ],
)
def test_every_value_is_kept(sql, row):
    with Database(":memory:") as db:
        result = db.sql.execute_raw(sql)
        assert result.rows == [row]
        assert result.columns == list(row)


def test_a_join_keeps_both_ids():
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE u (id, name)")
        db.engine.execute("CREATE TABLE o (id, user_id)")
        db.engine.execute("INSERT INTO u VALUES (1, 'Ada')")
        db.engine.execute("INSERT INTO o VALUES (7, 1)")
        rows = db.sql.execute_raw("SELECT * FROM u JOIN o ON o.user_id = u.id").rows
        assert rows == [{"id": 1, "name": "Ada", "id:1": 7, "user_id": 1}]
