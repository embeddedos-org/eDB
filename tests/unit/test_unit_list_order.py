"""The stores list their names in name order, not in creation order."""

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


def test_names_are_listed_in_order():
    with Database(":memory:") as db:
        for name in ("c", "a", "b"):
            db.sql.create_table(TableSchema(name, [ColumnDefinition("x", ColumnType.TEXT)]))
            db.docs.create_collection(name)
            db.fts.create_index(name, ["x"])
        assert db.sql.list_tables() == ["a", "b", "c"]
        assert db.docs.list_collections() == ["a", "b", "c"]
        assert db.fts.list_indexes() == ["a", "b", "c"]
