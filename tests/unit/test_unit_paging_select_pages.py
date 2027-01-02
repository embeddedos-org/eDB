# SPDX-License-Identifier: MIT
"""check_page_arg() beyond its unit tests, and paging through RelationalStore.select().

tests/unit/test_unit_paging.py checks check_page_arg()'s bounds with plain
ints and a handful of non-ints; test_unit_relational.py checks one limit, one
offset and the extreme values. These cover: int subclasses (accepted, and
bound by SQLite as the number), a minimum other than 0 or 1, values far below
the range, that the type is checked before the range, that select() checks its
paging arguments before it touches SQLite, and that walking a table page by
page returns every row exactly once.
"""

import enum

import pytest

from edb.core.engine import StorageEngine
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.core.paging import MAX_SQLITE_INT, check_page_arg
from edb.core.relational import RelationalStore


class PageSize(enum.IntEnum):
    SMALL = 2


class Count(int):
    pass


@pytest.fixture
def store():
    s = RelationalStore(StorageEngine(":memory:"))
    s.create_table(TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)]))
    s.insert_many("t", [{"id": i} for i in range(1, 8)])
    return s


@pytest.mark.parametrize("value", [PageSize.SMALL, Count(2)], ids=["IntEnum", "int_subclass"])
def test_an_int_subclass_other_than_bool_is_accepted(value):
    check_page_arg("limit", value, 1)


@pytest.mark.parametrize("value", [PageSize.SMALL, Count(2)], ids=["IntEnum", "int_subclass"])
def test_select_binds_an_int_subclass_as_its_number(store, value):
    rows = store.select("t", limit=value, offset=Count(1), order_by="id").rows
    assert [r["id"] for r in rows] == [2, 3]


def test_a_minimum_above_one_is_the_lower_bound():
    check_page_arg("page", 5, 5)
    with pytest.raises(ValueError) as excinfo:
        check_page_arg("page", 4, 5)
    assert str(excinfo.value) == f"page must be between 5 and {MAX_SQLITE_INT}, not 4"


@pytest.mark.parametrize("value", [-(2**63), -(2**64), -(10**30)])
def test_a_value_far_below_the_range_is_a_value_error_not_an_overflow(value):
    with pytest.raises(ValueError, match="offset must be between 0 and"):
        check_page_arg("offset", value)


def test_the_type_is_checked_before_the_range():
    # False is also below a minimum of 1, but it is refused for being a bool.
    with pytest.raises(TypeError, match="limit must be an int, not bool"):
        check_page_arg("limit", False, 1)


@pytest.mark.parametrize(
    "kwargs, error",
    [({"limit": 0}, ValueError), ({"offset": -1}, ValueError), ({"limit": 1.0}, TypeError)],
)
def test_select_checks_paging_before_it_touches_the_table(store, kwargs, error):
    # The table does not exist: a check made after the query would surface
    # sqlite3.OperationalError ("no such table") instead.
    with pytest.raises(error):
        store.select("missing", **kwargs)


def test_walking_the_table_page_by_page_returns_each_row_once(store):
    seen: list[int] = []
    offset = 0
    while True:
        page = store.select("t", limit=3, offset=offset, order_by="id").rows
        if not page:
            break
        seen.extend(r["id"] for r in page)
        offset += len(page)
    assert seen == [1, 2, 3, 4, 5, 6, 7]


def test_the_last_page_is_partial_and_the_next_is_empty(store):
    assert [r["id"] for r in store.select("t", limit=3, offset=6, order_by="id").rows] == [7]
    assert store.select("t", limit=3, offset=7, order_by="id").rows == []


def test_offset_without_a_limit_follows_the_order(store):
    rows = store.select("t", offset=4, order_by="id DESC").rows
    assert [r["id"] for r in rows] == [3, 2, 1]


def test_a_limit_above_the_row_count_returns_every_row(store):
    assert store.select("t", limit=1000).row_count == 7
