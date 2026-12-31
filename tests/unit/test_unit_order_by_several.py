"""select() sorts by several columns, each checked like a single one."""

import pytest

from edb.core.database import Database


@pytest.fixture
def sql():
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE t (a INTEGER, b INTEGER)")
        for a, b in ((1, 1), (2, 1), (1, 2), (2, 2)):
            db.sql.insert("t", {"a": a, "b": b})
        yield db.sql


@pytest.mark.parametrize(
    ("order_by", "rows"),
    [
        ("a, b", [(1, 1), (1, 2), (2, 1), (2, 2)]),
        ("a DESC,b", [(2, 1), (2, 2), (1, 1), (1, 2)]),
        ("b desc, a asc", [(1, 2), (2, 2), (1, 1), (2, 1)]),
    ],
)
def test_the_order(sql, order_by, rows):
    assert [(r["a"], r["b"]) for r in sql.select("t", order_by=order_by).rows] == rows


@pytest.mark.parametrize(
    "order_by", ["a,", ",a", "a,,b", "a, b; DROP TABLE t", "a, (SELECT 1)", "a, b UP", "a, 1"]
)
def test_each_part_is_checked(sql, order_by):
    with pytest.raises(ValueError, match="Invalid SQL"):
        sql.select("t", order_by=order_by)
