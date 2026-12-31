"""nullable=False holds for a primary key column."""

import sqlite3

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


def _table(db, col_type, **options):
    key = ColumnDefinition("id", col_type, primary_key=True, **options)
    db.sql.create_table(TableSchema("t", [key, ColumnDefinition("v", ColumnType.TEXT)]))


def test_a_text_key_cannot_be_null():
    with Database(":memory:") as db:
        _table(db, ColumnType.TEXT, nullable=False)
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            db.sql.insert("t", {"v": "x"})
        db.sql.insert("t", {"id": "a", "v": "x"})
        assert db.sql.count("t") == 1


def test_an_integer_key_is_still_assigned():
    with Database(":memory:") as db:
        _table(db, ColumnType.INTEGER, nullable=False)
        assert db.sql.insert("t", {"v": "x"}).last_row_id == 1
        assert db.sql.insert("t", {"id": None, "v": "y"}).last_row_id == 2
