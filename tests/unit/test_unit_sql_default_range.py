"""An integer default is stored exactly or refused."""

import pytest

from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema


def _schema(default):
    return TableSchema(
        "d",
        [
            ColumnDefinition("a", ColumnType.INTEGER),
            ColumnDefinition("b", ColumnType.INTEGER, default=default),
        ],
    )


@pytest.mark.parametrize("default", [2**63, -(2**63) - 1, 2**64 + 1])
def test_out_of_range_is_refused(default):
    with Database(":memory:") as db:
        with pytest.raises(ValueError, match="out of range"):
            db.sql.create_table(_schema(default))
        assert db.sql.list_tables() == []


@pytest.mark.parametrize("default", [2**63 - 1, -(2**63), 0])
def test_the_ends_of_the_range_are_exact(default):
    with Database(":memory:") as db:
        db.sql.create_table(_schema(default))
        db.sql.insert("d", {"a": 1})
        assert db.sql.select("d").rows == [{"a": 1, "b": default}]
