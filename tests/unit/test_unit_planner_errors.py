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


@pytest.mark.parametrize(
    "columns",
    [
        [{"nme": "id", "col_type": "INTEGER"}],  # an unknown field
        [{"name": "id"}],  # no col_type
        ["id INTEGER"],  # not an object
        [{"name": 5, "col_type": "INTEGER"}],  # a name that is not a string
        [{"name": "id", "col_type": "BLOBBY"}],  # an unknown type
        5,  # not a list
    ],
)
def test_a_malformed_create_table_column_is_reported_in_the_result(run, columns):
    # Each raised TypeError or KeyError from inside the planner: a 500 once
    # only the store's own errors were reported (eDB#367 review).
    result = run(
        {"type": "sql", "action": "create_table", "table": "x", "data": {"columns": columns}}
    )
    assert result.success is False
    assert "column" in result.error
    assert result.error.startswith(("Invalid column definition", "create_table 'columns'"))


def test_a_well_formed_create_table_still_works(run):
    result = run(
        {
            "type": "sql",
            "action": "create_table",
            "table": "x",
            "data": {"columns": [{"name": "id", "col_type": "INTEGER", "primary_key": True}]},
        }
    )
    assert result.success is True
    assert run({"type": "sql", "action": "select", "table": "x"}).success is True


@pytest.mark.parametrize(
    ("damage", "query"),
    [
        (
            "UPDATE _documents SET data = '{bad' WHERE doc_id = 'd1'",
            {"type": "document", "action": "find", "collection": "c"},
        ),
        (
            "UPDATE _kv SET value = '{bad' WHERE key = 'k'",
            {"type": "kv", "action": "get", "key": "k"},
        ),
    ],
)
def test_stored_data_that_is_not_json_is_raised(damage, query):
    # It was reported as success=False, the client's fault; it is damage in
    # the database (eDB#367 review).
    import json

    db = Database(":memory:")
    db.docs.insert("c", {"a": 1}, doc_id="d1")
    db.kv.set("k", 1)
    db.engine.execute(damage)
    with pytest.raises(json.JSONDecodeError):
        QueryPlanner(db).execute(QueryParser().parse(query))
    db.close()


@pytest.mark.parametrize(
    "query",
    [
        {"type": "kv", "action": "set", "key": "k", "value": {1, 2}},
        {"type": "document", "action": "insert", "collection": "c", "data": {"a": {1}}},
        {"type": "document", "action": "insert", "collection": "c", "data": {"a": object()}},
    ],
)
def test_a_value_only_python_can_pass_is_refused_by_the_parser(query):
    # The store's json.dumps() raised TypeError, which the planner no longer
    # reports as a refused query (eDB#367 review): the parser refuses it first.
    from edb.query.parser import QueryParseError

    with pytest.raises(QueryParseError, match="value is not JSON"):
        QueryParser().parse(query)


def test_sql_row_data_may_still_hold_bytes(run):
    # SQL data is not stored as JSON: bytes are a BLOB, so they are not refused.
    run({"type": "sql", "action": "raw", "raw_sql": "CREATE TABLE b (id INTEGER, v BLOB)"})
    result = run(
        {"type": "sql", "action": "insert", "table": "b", "data": {"id": 1, "v": b"\x00\x01"}}
    )
    assert result.success is True
    assert run({"type": "sql", "action": "select", "table": "b"}).data[0]["v"] == b"\x00\x01"


@pytest.mark.parametrize(
    "value",
    [
        {"s": "x", "i": 1, "f": 1.5, "b": True, "n": None, "l": [1, [2]], "t": (1, 2)},
        {1, 2},
        frozenset(),
        object(),
        b"bytes",
        {"deep": [{"x": {3}}]},
    ],
)
def test_the_parser_refuses_exactly_what_json_dumps_refuses(value):
    # The storability check walks the value instead of serializing it, so it
    # must agree with json.dumps(), which the store then calls.
    import json

    from edb.query.parser import QueryParseError

    try:
        json.dumps(value)
        storable = True
    except TypeError:
        storable = False
    query = {"type": "kv", "action": "set", "key": "k", "value": value}
    if storable:
        QueryParser().parse(query)
    else:
        with pytest.raises(QueryParseError, match="value is not JSON"):
            QueryParser().parse(query)


def test_a_value_is_checked_without_serializing_it(monkeypatch):
    # The store serializes it once to write it; the check used to serialize it
    # a second time, about a fifth of a document insert's time (eDB#367 review).
    import json

    calls = []
    real_dumps = json.dumps

    def counting_dumps(*args, **kwargs):
        calls.append(args)
        return real_dumps(*args, **kwargs)

    monkeypatch.setattr(json, "dumps", counting_dumps)
    QueryParser().parse(
        {"type": "document", "action": "insert", "collection": "c", "data": {"a": [1, {"b": 2}]}}
    )
    QueryParser().parse({"type": "kv", "action": "set", "key": "k", "value": {"a": 1}})
    assert calls == []


def test_stored_text_that_is_not_utf8_is_still_reported_in_the_result():
    # A limit, pinned: this is damage in the database too, but SQLite raises it
    # as sqlite3.OperationalError, the same class as a query error, so it stays
    # a result. Telling them apart would mean matching SQLite's messages.
    db = Database(":memory:")
    db.docs.insert("c", {"a": 1}, doc_id="d1")
    db.engine.execute("UPDATE _documents SET data = CAST(X'7B2261223AFF7D' AS TEXT)")
    result = QueryPlanner(db).execute(
        QueryParser().parse({"type": "document", "action": "find", "collection": "c"})
    )
    assert result.success is False
    assert "UTF-8" in (result.error or "")
    db.close()
