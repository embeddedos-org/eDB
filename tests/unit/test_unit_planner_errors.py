"""QueryPlanner.execute() reports a query the store refuses, and raises
anything else (eDB#367).

It caught every Exception and reported it as success=False, so a bug looked
like a fault in the query, and POST /ebot/query answered it with a 400 and the
exception's text.
"""

import sqlite3

import pytest

from edb.core.database import Database
from edb.core.relational import RelationalStore
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def run():
    db = Database(":memory:")
    db.sql.execute_raw("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    db.sql.insert("t", {"id": 1, "v": "a"})
    planner = QueryPlanner(db)
    yield lambda query: planner.execute(QueryParser().parse(query))
    db.close()


@pytest.mark.parametrize(
    ("query", "error"),
    [
        # sqlite3.Error: SQLite refuses the query.
        ({"type": "sql", "action": "select", "table": "nosuch"}, "no such table: nosuch"),
        ({"type": "sql", "action": "insert", "table": "t", "data": {"id": 1}}, "UNIQUE"),
        ({"type": "sql", "action": "raw", "raw_sql": "SELEC 1"}, "syntax error"),
        # ValueError: the store's own check.
        (
            {"type": "sql", "action": "select", "table": "t", "order_by": "id; drop"},
            "Invalid SQL ORDER BY clause",
        ),
        # OverflowError: an integer SQLite cannot hold.
        (
            {"type": "sql", "action": "insert", "table": "t", "data": {"id": 2**63}},
            "too large",
        ),
    ],
)
def test_a_query_the_store_refuses_is_reported_in_the_result(run, query, error):
    result = run(query)
    assert result.success is False
    assert error in result.error


@pytest.mark.parametrize("bug", [RuntimeError, TypeError, KeyError, AttributeError])
def test_any_other_error_is_raised(run, monkeypatch, bug):
    # It was returned as success=False with the exception's text.
    def select(self, *args, **kwargs):
        raise bug("simulated: a bug in the store")

    monkeypatch.setattr(RelationalStore, "select", select)
    with pytest.raises(bug, match="simulated"):
        run({"type": "sql", "action": "select", "table": "t"})


def test_an_interrupt_is_raised(run, monkeypatch):
    def select(self, *args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(RelationalStore, "select", select)
    with pytest.raises(KeyboardInterrupt):
        run({"type": "sql", "action": "select", "table": "t"})


def test_an_outage_is_still_reported_in_the_result(run, monkeypatch):
    # A locked database is not the query's fault, but SQLite raises it as the
    # same sqlite3.Error; the planner cannot tell them apart without matching
    # messages, so it stays a result, as before.
    def select(self, *args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(RelationalStore, "select", select)
    result = run({"type": "sql", "action": "select", "table": "t"})
    assert (result.success, result.error) == (False, "database is locked")
