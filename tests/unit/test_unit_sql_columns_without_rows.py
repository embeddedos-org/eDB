"""select() reports its columns when no row matches."""

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    with Database(":memory:") as database:
        columns = [ColumnDefinition("id", ColumnType.INTEGER), ColumnDefinition("b", ColumnType.TEXT)]
        database.sql.create_table(TableSchema("t", columns))
        yield database


def test_select(db):
    assert db.sql.select("t").columns == ["id", "b"]
    assert db.sql.select("t", columns=["b"], where={"id": 1}).columns == ["b"]


def test_a_column_named_twice_is_listed_once_as_in_the_rows(db):
    db.sql.insert("t", {"id": 1})
    result = db.sql.select("t", columns=["id", "id"])
    assert result.columns == list(result.rows[0]) == ["id"]


def test_query_layer(db):
    query = QueryParser().parse({"type": "sql", "action": "select", "table": "t"})
    assert QueryPlanner(db).execute(query).metadata["columns"] == ["id", "b"]
