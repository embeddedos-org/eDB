# SPDX-License-Identifier: MIT
"""Regression: update() and delete() with an empty where dict.

An empty where dict causes _where() to return an empty string, producing
invalid SQL like ``DELETE FROM t WHERE `` (trailing WHERE with no predicate).
SQLite raises OperationalError("incomplete input"), which is confusing.
The fix guards against empty where dicts with a clear ValueError, matching
select()'s existing guard.
"""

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


def _rows(store):
    return {r["id"]: r["val"] for r in store.select("items").rows}


class TestEmptyWhereGuard:
    def test_update_empty_where_raises_valueerror(self, store):
        """update() with {} must raise ValueError, not OperationalError.

        Asserting the rows afterwards matters: an implementation that runs the
        unfiltered UPDATE and *then* raises would satisfy pytest.raises alone
        while having rewritten every row, which is the accident the guard exists
        to prevent.
        """
        before = _rows(store)
        with pytest.raises(ValueError, match="empty"):
            store.update("items", {"val": "x"}, {})
        assert _rows(store) == before

    def test_delete_empty_where_raises_valueerror(self, store):
        """delete() with {} must raise ValueError, and must not delete anything."""
        before = _rows(store)
        with pytest.raises(ValueError, match="empty"):
            store.delete("items", {})
        assert _rows(store) == before

    def test_where_emptied_mid_call_cannot_become_an_unfiltered_write(self, store):
        """A where dict emptied after the guard runs must not reach the SQL.

        _where() reads the dict again after the guard checked it, so without a
        snapshot a dict that empties in between passes the guard and still builds
        a bare ``WHERE``. dict() copies via keys(), so hooking items() mutates
        only on the unsnapshotted path.
        """
        class ClearOnItems(dict):
            def items(self):
                self.clear()
                return super().items()

        before = _rows(store)
        store.update("items", {"val": "z"}, ClearOnItems({"id": 1}))
        after = _rows(store)
        assert after[1] == "z"
        assert after[2] == before[2]

        store.delete("items", ClearOnItems({"id": 1}))
        assert set(_rows(store)) == {2}

    def test_data_grown_mid_call_keeps_columns_and_values_aligned(self, store):
        """A data dict that grows mid-call must not desynchronise SET from values.

        The SET column list comes from data's keys and the parameters from
        data's values, read in two separate statements. Without a snapshot a key
        added in between yields more values than placeholders.
        """
        class GrowOnValues(dict):
            def values(self):
                self["id"] = 99
                return super().values()

        store.update("items", GrowOnValues({"val": "q"}), {"id": 1})
        after = _rows(store)
        assert after[1] == "q"
        assert set(after) == {1, 2}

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
