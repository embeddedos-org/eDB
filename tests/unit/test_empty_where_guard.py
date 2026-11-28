# SPDX-License-Identifier: MIT
"""Regression: update() and delete() with an empty where dict.

An empty where dict causes _where() to return an empty string, producing
invalid SQL like ``DELETE FROM t WHERE `` (trailing WHERE with no predicate).
SQLite raises OperationalError("incomplete input"), which is confusing.
The fix guards against empty where dicts with a clear ValueError, matching
select()'s existing guard.
"""

import sqlite3

import pytest

from edb.core.engine import StorageEngine
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.core.relational import RelationalStore


@pytest.fixture
def store():
    s = RelationalStore(StorageEngine(":memory:"))
    s.create_table(
        TableSchema(
            name="items",
            columns=[
                ColumnDefinition("id", ColumnType.INTEGER, primary_key=True),
                ColumnDefinition("val", ColumnType.TEXT),
            ],
        )
    )
    s.insert("items", {"id": 1, "val": "a"})
    s.insert("items", {"id": 2, "val": "b"})
    return s


class TestEmptyWhereGuard:
    def test_update_empty_where_raises_valueerror(self, store):
        """update() with {} must raise ValueError, not OperationalError."""
        with pytest.raises(ValueError, match="empty"):
            store.update("items", {"val": "x"}, {})

    def test_delete_empty_where_raises_valueerror(self, store):
        """delete() with {} must raise ValueError, not OperationalError."""
        with pytest.raises(ValueError, match="empty"):
            store.delete("items", {})

    def test_update_non_empty_where_still_works(self, store):
        store.update("items", {"val": "z"}, {"id": 1})
        rows = store.select("items").rows
        vals = {r["id"]: r["val"] for r in rows}
        assert vals[1] == "z"
        assert vals[2] == "b"

    def test_delete_non_empty_where_still_works(self, store):
        store.delete("items", {"id": 1})
        rows = store.select("items").rows
        assert len(rows) == 1
        assert rows[0]["id"] == 2
