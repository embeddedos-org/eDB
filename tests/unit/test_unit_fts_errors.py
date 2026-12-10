"""FullTextSearch.search() raises errors instead of returning no results (eDB#413).

Every error came back as [], the same as a search that matched nothing, so a
caller could not tell a malformed query or a failing database from no match.
A query FTS5 refuses is now a ValueError; any other error is raised unchanged.
"""

import sqlite3

import pytest

from edb.core import engine as engine_module
from edb.core.database import Database


@pytest.fixture
def db():
    database = Database(":memory:")
    database.fts.create_index("notes", ["title", "body"])
    database.fts.index_document("notes", "d1", {"title": "hello", "body": "world"})
    yield database
    database.close()


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ('"hello', "unterminated string"),
        ("nosuchcol:hello", "no such column"),
        ("hello AND", "syntax error"),
        ("it's", "syntax error"),
        ("", "syntax error"),
    ],
)
def test_a_query_fts5_refuses_is_a_value_error(db, query, reason):
    with pytest.raises(ValueError, match="refused query") as caught:
        db.fts.search("notes", query)
    assert reason in str(caught.value)
    # SQLite's own error is kept as the cause.
    assert isinstance(caught.value.__cause__, sqlite3.OperationalError)


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("disk I/O error", sqlite3.SQLITE_IOERR),
        ("database is locked", sqlite3.SQLITE_BUSY),
        ("database disk image is malformed", sqlite3.SQLITE_CORRUPT),
    ],
)
def test_a_database_fault_is_raised_as_it_is(db, monkeypatch, message, code):
    execute = engine_module._Connection.execute

    def failing(conn, sql, *args):
        if " MATCH " in sql:
            error = sqlite3.OperationalError(message)
            error.sqlite_errorcode = code
            raise error
        return execute(conn, sql, *args)

    monkeypatch.setattr(engine_module._Connection, "execute", failing)
    with pytest.raises(sqlite3.OperationalError, match=message):
        db.fts.search("notes", "hello")


def test_an_error_without_a_code_is_raised_as_it_is(db, monkeypatch):
    # Not every OperationalError carries an SQLite code; one without is not
    # taken for the query's fault.
    execute = engine_module._Connection.execute

    def failing(conn, sql, *args):
        if " MATCH " in sql:
            raise sqlite3.OperationalError("simulated: no code")
        return execute(conn, sql, *args)

    monkeypatch.setattr(engine_module._Connection, "execute", failing)
    with pytest.raises(sqlite3.OperationalError, match="no code"):
        db.fts.search("notes", "hello")


def test_a_bug_is_raised_as_it_is(db, monkeypatch):
    execute = engine_module._Connection.execute

    def failing(conn, sql, *args):
        if " MATCH " in sql:
            raise RuntimeError("simulated: a bug")
        return execute(conn, sql, *args)

    monkeypatch.setattr(engine_module._Connection, "execute", failing)
    with pytest.raises(RuntimeError, match="a bug"):
        db.fts.search("notes", "hello")


def test_an_index_whose_table_was_dropped_outside_edb_raises(db):
    # SQLITE_ERROR too, but not the query's fault: the message gives the index
    # and SQLite's reason.
    db.engine.execute("DROP TABLE _fts_notes")
    with pytest.raises(ValueError, match="index 'notes'") as caught:
        db.fts.search("notes", "hello")
    assert "no such table" in str(caught.value)


def test_valid_searches_and_a_missing_index_are_unchanged(db):
    assert [r.doc_id for r in db.fts.search("notes", "hello")] == ["d1"]
    assert db.fts.search("notes", "nothing") == []
    assert [r.doc_id for r in db.fts.search("notes", "title:hello OR body:nothing")] == ["d1"]
    assert db.fts.search("no_such_index", "hello") == []
