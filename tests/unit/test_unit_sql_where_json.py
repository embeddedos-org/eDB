"""A where value that is a dict or list matches the JSON text it was stored as."""

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


@pytest.fixture
def sql():
    with Database(":memory:") as db:
        db.sql.create_table(
            TableSchema(
                "t",
                [ColumnDefinition("id", ColumnType.INTEGER), ColumnDefinition("j", ColumnType.JSON)],
            )
        )
        db.sql.insert("t", {"id": 1, "j": {"x": 1}})
        db.sql.insert("t", {"id": 2, "j": [1, 2]})
        yield db.sql


@pytest.mark.parametrize(("value", "row_id"), [({"x": 1}, 1), ([1, 2], 2), ((1, 2), 2)])
def test_select_and_count(sql, value, row_id):
    assert [r["id"] for r in sql.select("t", where={"j": value}).rows] == [row_id]
    assert sql.count("t", {"j": value}) == 1


def test_update_and_delete(sql):
    assert sql.update("t", {"id": 9}, {"j": {"x": 1}}).affected_rows == 1
    assert sql.delete("t", {"j": [1, 2]}).affected_rows == 1
    assert [r["id"] for r in sql.select("t").rows] == [9]


def test_a_value_json_cannot_hold_is_refused(sql):
    with pytest.raises(ValueError, match="not JSON"):
        sql.select("t", where={"j": [{1}]})
