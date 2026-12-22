"""create_table column flags are booleans."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


def _create(db, **options):
    column = {"name": "a", "col_type": "TEXT", **options}
    query = {"type": "sql", "action": "create_table", "table": "t", "data": {"columns": [column]}}
    return QueryPlanner(db).execute(QueryParser().parse(query))


@pytest.mark.parametrize("flag", ["primary_key", "nullable", "unique"])
@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_a_flag_that_is_not_a_boolean_is_refused(flag, value):
    with Database(":memory:") as db:
        result = _create(db, **{flag: value})
        assert not result.success
        assert f"{flag} must be true or false" in result.error
        assert db.sql.list_tables() == []


def test_booleans_still_work():
    with Database(":memory:") as db:
        assert _create(db, primary_key=False, nullable=False, unique=True).success
