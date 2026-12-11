"""FullTextSearch.search() raises errors instead of returning no results (eDB#413).

Every error came back as [], the same as a search that matched nothing, so a
caller could not tell a malformed query or a failing database from no match.
A query FTS5 refuses is now an FTSQueryError (a ValueError); damage to the
index and any other error are raised unchanged. quote_query() makes any text a
query FTS5 accepts. SQLite's own wording differs between versions, so the
tests check codes and types, not its messages.
"""

import json
import sqlite3

import pytest

from edb.core import engine as engine_module
from edb.core.database import Database
from edb.core.fts import FTSQueryError, quote_query


@pytest.fixture
def db():
    database = Database(":memory:")
    database.fts.create_index("notes", ["title", "body"])
    database.fts.index_document("notes", "d1", {"title": "hello", "body": "world"})
    yield database
    database.close()


@pytest.mark.parametrize("query", ['"hello', "nosuchcol:hello", "hello AND", "it's", ""])
def test_a_query_fts5_refuses_is_an_fts_query_error(db, query):
    with pytest.raises(FTSQueryError) as caught:
        db.fts.search("notes", query)
    # A ValueError still, so code that catches ValueError keeps working.
    assert isinstance(caught.value, ValueError)
    assert "index 'notes'" in str(caught.value)
    assert repr(query) in str(caught.value)
    # SQLite's own error is kept as the cause.
    cause = caught.value.__cause__
    assert isinstance(cause, sqlite3.OperationalError)
    assert cause.sqlite_errorcode == sqlite3.SQLITE_ERROR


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


def _drop_body_column(db):
    db.engine.execute("DROP TABLE _fts_notes")
    db.engine.execute("CREATE VIRTUAL TABLE _fts_notes USING fts5(doc_id UNINDEXED, title)")


def _record_a_missing_field(db):
    fields = json.dumps(["title", "body", "gone"])
    db.engine.execute("UPDATE _fts_meta SET fields = ? WHERE index_name = 'notes'", (fields,))


@pytest.mark.parametrize(
    "damage",
    [
        lambda db: db.engine.execute("DROP TABLE _fts_notes"),
        _drop_body_column,
        _record_a_missing_field,
    ],
    ids=["table dropped", "column dropped", "field not in the table"],
)
def test_damage_to_the_index_is_raised_as_sqlites_error(db, damage):
    # SQLITE_ERROR too, but not the query's fault, so not an FTSQueryError.
    damage(db)
    with pytest.raises(sqlite3.OperationalError) as caught:
        db.fts.search("notes", "hello")
    assert not isinstance(caught.value, ValueError)
    assert caught.value.sqlite_errorcode == sqlite3.SQLITE_ERROR


def test_a_bad_query_on_an_intact_index_is_still_the_querys_fault(db):
    # The damage check passes for an index whose table has every field, even
    # when the query names a column that does not exist.
    with pytest.raises(FTSQueryError):
        db.fts.search("notes", "gone:hello")


@pytest.mark.parametrize(
    "text", ["it's", "hello-world", "C++", 'say "hi"', "a AND", "(x", "", "x\x00y"]
)
def test_quote_query_makes_any_text_a_literal_phrase(db, text):
    db.fts.index_document("notes", "d2", {"title": text, "body": "other"})
    found = [r.doc_id for r in db.fts.search("notes", quote_query(text))]
    if text:
        assert "d2" in found
    else:
        assert found == []


def test_quote_query_doubles_quotes():
    assert quote_query('say "hi"') == '"say ""hi"""'


def test_quote_query_turns_nul_into_a_space():
    # FTS5 stops reading a query at NUL, which left the phrase unterminated.
    assert quote_query("x\x00y") == '"x y"'


def test_valid_searches_and_a_missing_index_are_unchanged(db):
    assert [r.doc_id for r in db.fts.search("notes", "hello")] == ["d1"]
    assert db.fts.search("notes", "nothing") == []
    assert [r.doc_id for r in db.fts.search("notes", "title:hello OR body:nothing")] == ["d1"]
    assert db.fts.search("no_such_index", "hello") == []
