# SPDX-License-Identifier: MIT
"""RelationalStore refuses a NaN column value instead of storing NULL.

SQLite binds a float NaN as NULL, so insert(), insert_many() and update()
stored NULL in that column and reported success. The same function already
refused a NaN inside a dict or list (check_json_value()). The API routes and
the query layer refuse NaN before it reaches the store; this covers callers of
the store itself.
"""

import math

import pytest

from edb.core.database import Database

NAN = float("nan")


@pytest.fixture
def m(db: Database) -> Database:
    db.sql.execute_raw("CREATE TABLE m (id INTEGER PRIMARY KEY, v REAL)")
    return db


def test_insert_refuses_nan_and_stores_nothing(m: Database) -> None:
    with pytest.raises(ValueError, match="NaN"):
        m.sql.insert("m", {"v": NAN})
    assert m.sql.select("m").rows == []


def test_insert_many_refuses_nan_and_stores_nothing(m: Database) -> None:
    with pytest.raises(ValueError, match="NaN"):
        m.sql.insert_many("m", [{"v": 1.0}, {"v": NAN}])
    assert m.sql.select("m").rows == []


def test_update_refuses_nan_and_keeps_the_value(m: Database) -> None:
    m.sql.insert("m", {"v": 1.5})
    with pytest.raises(ValueError, match="NaN"):
        m.sql.update("m", {"v": NAN}, {"id": 1})
    assert m.sql.select("m").rows == [{"id": 1, "v": 1.5}]


def test_finite_and_infinite_floats_are_still_stored(m: Database) -> None:
    m.sql.insert("m", {"v": 2.5})
    m.sql.insert("m", {"v": math.inf})
    assert [r["v"] for r in m.sql.select("m", order_by="id").rows] == [2.5, math.inf]
