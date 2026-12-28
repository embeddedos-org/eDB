"""create_table() does not report a table with other columns as created."""

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


def table(*names):
    return TableSchema("t", [ColumnDefinition(n, ColumnType.TEXT) for n in names])


def test_other_columns_are_refused_and_the_table_is_kept():
    with Database(":memory:") as db:
        db.sql.create_table(table("a"))
        db.sql.insert("t", {"a": "x"})
        with pytest.raises(ValueError, match=r"'t' already exists with columns \['a'\]"):
            db.sql.create_table(table("a", "b"))
        assert db.sql.select("t").rows == [{"a": "x"}]


def test_the_same_columns_can_be_created_again():
    with Database(":memory:") as db:
        db.sql.create_table(table("a", "b"))
        db.sql.create_table(table("B", "a"))
        assert db.sql.list_tables() == ["t"]
