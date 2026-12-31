"""An empty data dict or column list is refused by name, not by an SQL syntax error."""

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


@pytest.fixture
def sql():
    with Database(":memory:") as db:
        db.sql.create_table(TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER)]))
        yield db.sql


def test_insert(sql):
    with pytest.raises(ValueError, match="data must not be empty"):
        sql.insert("t", {})
    with pytest.raises(ValueError, match="rows must not be empty"):
        sql.insert_many("t", [{}, {}])
    assert sql.count("t") == 0


def test_update(sql):
    sql.insert("t", {"id": 1})
    with pytest.raises(ValueError, match="data must not be empty"):
        sql.update("t", {}, {"id": 1})


def test_create_table(sql):
    with pytest.raises(ValueError, match="columns must not be empty"):
        sql.create_table(TableSchema("empty", []))
    assert sql.list_tables() == ["t"]
