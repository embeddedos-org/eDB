# SPDX-License-Identifier: MIT
"""Edge cases of the relational store's identifier and ORDER BY allowlist.

Table and column names and the ORDER BY clause are pasted into the SQL text,
so RelationalStore only lets plain ASCII identifiers through (_ident) and only
``column`` or ``column ASC|DESC`` for ORDER BY (_order_by). The existing tests
use one injection string; these cover the boundaries of the allowlist itself:
a trailing newline (which ``re.match`` with ``$`` would let through), non-ASCII
letters, a leading digit, the empty name, the direction keyword's case and the
clause's shape, and the count() and drop_table() paths.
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
                ColumnDefinition("qty", ColumnType.INTEGER),
            ],
        )
    )
    s.insert_many("items", [{"id": 1, "qty": 30}, {"id": 2, "qty": 10}, {"id": 3, "qty": 20}])
    return s


@pytest.mark.parametrize(
    "name",
    [
        "items\n",
        "",
        "1items",
        "itéms",
        "\uff49\uff54\uff45\uff4d\uff53",
        "it-ems",
        "items;",
        "main.items",
        '"items"',
    ],
    ids=[
        "trailing_newline",
        "empty",
        "leading_digit",
        "non_ascii_letter",
        "fullwidth_letters",
        "hyphen",
        "semicolon",
        "qualified",
        "quoted",
    ],
)
def test_a_table_name_outside_the_allowlist_is_refused(store, name):
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        store.select(name)


def test_a_column_name_with_a_trailing_newline_is_refused_everywhere(store):
    for call in (
        lambda: store.select("items", columns=["qty\n"]),
        lambda: store.select("items", where={"qty\n": 10}),
        lambda: store.insert("items", {"qty\n": 1}),
        lambda: store.update("items", {"qty\n": 1}, {"id": 1}),
    ):
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            call()
    assert [r["qty"] for r in store.select("items", order_by="id").rows] == [30, 10, 20]


@pytest.mark.parametrize("name", ["_private", "T", "a1_B2", "x" * 200])
def test_names_inside_the_allowlist_work(name):
    s = RelationalStore(StorageEngine(":memory:"))
    s.create_table(TableSchema(name=name, columns=[ColumnDefinition(name, ColumnType.INTEGER)]))
    s.insert(name, {name: 7})
    assert s.select(name, columns=[name]).rows == [{name: 7}]


def test_count_refuses_a_bad_where_key_before_counting(store):
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        store.count("items", where={"qty OR 1=1": 0})


def test_drop_table_refuses_a_name_that_would_drop_another_table(store):
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        store.drop_table("nope; DROP TABLE items")
    assert store.list_tables() == ["items"]


@pytest.mark.parametrize("direction", ["desc", "Desc", "DESC", "dEsC"])
def test_order_by_direction_is_case_insensitive(store, direction):
    rows = store.select("items", order_by=f"qty {direction}").rows
    assert [r["qty"] for r in rows] == [30, 20, 10]


@pytest.mark.parametrize("direction", ["asc", "ASC"])
def test_order_by_ascending_is_accepted_in_any_case(store, direction):
    rows = store.select("items", order_by=f"qty {direction}").rows
    assert [r["qty"] for r in rows] == [10, 20, 30]


def test_order_by_tolerates_extra_whitespace_between_column_and_direction(store):
    rows = store.select("items", order_by="  qty \t DESC  ").rows
    assert [r["qty"] for r in rows] == [30, 20, 10]


@pytest.mark.parametrize(
    "clause",
    [
        "   ",
        "qty DESC id",
        "qty DESCENDING",
        "qty NULLS",
        "qty, id",
        "qty DESC, id",
        "qty COLLATE",
        "1",
        "random()",
    ],
)
def test_order_by_of_any_other_shape_is_refused(store, clause):
    with pytest.raises(ValueError, match="Invalid SQL"):
        store.select("items", order_by=clause)


def test_an_empty_order_by_string_means_no_ordering_clause(store):
    # "" is falsy, so it is treated like None rather than refused.
    assert store.select("items", order_by="").row_count == 3
