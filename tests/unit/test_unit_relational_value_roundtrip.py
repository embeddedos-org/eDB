# SPDX-License-Identifier: MIT
"""Values that go into RelationalStore come back out unchanged.

test_unit_relational.py writes ASCII names and small ints. These cover the
values at the edges: non-ASCII and astral-plane text (also as a where key's
value), an embedded NUL, the 64-bit integer bounds, bool in a BOOLEAN column
(stored as 0/1 and matched by True/False), bytes-like BLOBs, JSON with
non-ASCII text, and the shape of what select() and count() return: columns in
the order asked for, an empty table, and counts for several rows changed or
deleted at once.
"""

import json

import pytest

from edb.core.engine import StorageEngine
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.core.relational import RelationalStore


@pytest.fixture
def store():
    s = RelationalStore(StorageEngine(":memory:"))
    s.create_table(
        TableSchema(
            name="vals",
            columns=[
                ColumnDefinition("id", ColumnType.INTEGER, primary_key=True),
                ColumnDefinition("txt", ColumnType.TEXT),
                ColumnDefinition("n", ColumnType.INTEGER),
                ColumnDefinition("flag", ColumnType.BOOLEAN),
                ColumnDefinition("raw", ColumnType.BLOB),
                ColumnDefinition("doc", ColumnType.JSON),
            ],
        )
    )
    return s


@pytest.mark.parametrize(
    "text",
    ["héllo", "日本語", "emoji \U0001f600", "é", "a\x00b", "", "  padded  ", "'; --"],
    ids=["latin1", "cjk", "astral", "combining", "nul", "empty", "spaces", "sql_chars"],
)
def test_text_round_trips_and_matches_in_where(store, text):
    store.insert("vals", {"id": 1, "txt": text})
    store.insert("vals", {"id": 2, "txt": "other"})
    assert store.select("vals", columns=["txt"], where={"id": 1}).rows == [{"txt": text}]
    assert [r["id"] for r in store.select("vals", where={"txt": text}).rows] == [1]
    assert store.count("vals", where={"txt": text}) == 1


@pytest.mark.parametrize("n", [2**63 - 1, -(2**63), 0, -1])
def test_64_bit_integer_bounds_round_trip(store, n):
    store.insert("vals", {"id": 1, "n": n})
    assert store.select("vals", where={"n": n}).rows[0]["n"] == n


def test_a_boolean_is_stored_as_0_or_1_and_matched_by_true_or_false(store):
    store.insert_many("vals", [{"id": 1, "flag": True}, {"id": 2, "flag": False}])
    rows = store.select("vals", columns=["id", "flag"], order_by="id").rows
    assert rows == [{"id": 1, "flag": 1}, {"id": 2, "flag": 0}]
    assert [r["id"] for r in store.select("vals", where={"flag": True}).rows] == [1]
    assert store.count("vals", where={"flag": False}) == 1


@pytest.mark.parametrize("blob", [b"\x00\x01\xff", bytearray(b"\x00ab"), memoryview(b"xyz"), b""])
def test_bytes_like_values_come_back_as_bytes(store, blob):
    store.insert("vals", {"id": 1, "raw": blob})
    got = store.select("vals").rows[0]["raw"]
    assert type(got) is bytes
    assert got == bytes(blob)


def test_json_with_non_ascii_text_is_stored_as_json_that_decodes_back(store):
    value = {"name": "Zoë", "tags": ["日本", "\U0001f600"], "n": 1}
    store.insert("vals", {"id": 1, "doc": value})
    stored = store.select("vals").rows[0]["doc"]
    assert isinstance(stored, str)
    assert json.loads(stored) == value


def test_select_returns_columns_in_the_order_asked_for(store):
    store.insert("vals", {"id": 1, "txt": "a", "n": 5})
    result = store.select("vals", columns=["n", "id", "txt"])
    assert result.columns == ["n", "id", "txt"]
    assert list(result.rows[0]) == ["n", "id", "txt"]


def test_select_on_an_empty_table_returns_no_rows_and_no_columns(store):
    result = store.select("vals")
    assert result.rows == []
    assert result.columns == []
    assert result.affected_rows == 0
    assert store.count("vals") == 0


def test_update_and_delete_report_every_row_they_change(store):
    store.insert_many("vals", [{"id": i, "n": i % 2} for i in range(1, 7)])
    assert store.update("vals", {"txt": "odd"}, {"n": 1}).affected_rows == 3
    assert store.count("vals", where={"txt": "odd"}) == 3
    assert store.delete("vals", {"n": 0}).affected_rows == 3
    assert [r["id"] for r in store.select("vals", order_by="id").rows] == [1, 3, 5]


def test_count_with_a_none_value_counts_null_rows(store):
    store.insert_many("vals", [{"id": 1, "n": None}, {"id": 2, "n": 3}, {"id": 3, "n": None}])
    assert store.count("vals", where={"n": None}) == 2
    assert store.count("vals", where={"n": None, "id": 3}) == 1
