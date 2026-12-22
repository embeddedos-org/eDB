"""Tables and columns may be named with an SQL keyword."""

import sqlite3

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


@pytest.fixture
def sql():
    with Database(":memory:") as db:
        db.sql.create_table(
            TableSchema(
                "group",
                [
                    ColumnDefinition("select", ColumnType.INTEGER, primary_key=True),
                    ColumnDefinition("order", ColumnType.TEXT),
                ],
            )
        )
        yield db.sql


def test_every_call_takes_a_keyword_name(sql):
    sql.insert("group", {"order": "b"})
    sql.insert_many("group", [{"order": "a"}, {"order": None}])
    found = sql.select("group", columns=["order"], where={"select": 1}, order_by="order DESC")
    assert found.rows == [{"order": "b"}]
    assert [r["select"] for r in sql.select("group", order_by="order").rows] == [3, 2, 1]
    assert sql.count("group", {"order": None}) == 1
    assert sql.update("group", {"order": "z"}, {"order": "a"}).affected_rows == 1
    assert sql.delete("group", {"order": "z"}).affected_rows == 1
    sql.drop_table("group")
    assert sql.list_tables() == []


def test_a_column_that_does_not_exist_is_still_an_error(sql):
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        sql.select("group", where={"nosuch": 1})
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        sql.select("group", order_by="nosuch")


@pytest.mark.parametrize("name", ["a]b", "a b", "[a]", ""])
def test_a_name_that_is_not_plain_is_still_refused(sql, name):
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        sql.select(name)
