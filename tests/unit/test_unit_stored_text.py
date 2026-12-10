"""Stored text that is not valid UTF-8 is raised as damage, not a bad query (eDB#406).

sqlite3 raised OperationalError, the error a bad query gives, so the query
planner reported it as the query's fault, and the message quoted the stored
text. The engine now decodes text itself and raises StoredTextError, which
leaves the text out.
"""

import sqlite3
import threading

import pytest

from edb.core.database import Database
from edb.core.engine import StoredTextError, _decode_text
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner

# '{"secret":"card 4111\xff"}': JSON whose text holds one byte that is not UTF-8.
DAMAGED = "CAST(X'7B22736563726574223A22636172642034313131FF227D' AS TEXT)"


@pytest.fixture
def db():
    database = Database(":memory:")
    yield database
    database.close()


def test_valid_text_reads_as_before(db):
    data = {"name": "café", "city": "東京", "note": "🙂", "empty": ""}
    db.docs.insert("c", data, doc_id="d1")
    assert db.docs.find_by_id("c", "d1").data == data
    assert _decode_text("café".encode()) == "café"


def test_text_that_is_not_utf8_is_raised_without_the_stored_text(db):
    db.docs.insert("notes", {"secret": "card 4111"}, doc_id="d1")
    db.engine.execute(f"UPDATE _documents SET data = {DAMAGED}")
    with pytest.raises(StoredTextError) as caught:
        db.docs.find("notes")
    error = caught.value
    assert "4111" not in str(error)
    # Nor kept where a traceback or a logger could print it.
    assert error.__cause__ is None
    assert error.__context__ is None


def test_it_is_still_an_sqlite_error():
    # Code that carries on past a database error (startup checks, eBot's
    # table list) still does.
    assert issubclass(StoredTextError, sqlite3.Error)


def test_a_connection_opened_by_another_thread_checks_too(db):
    db.docs.insert("notes", {"secret": "card 4111"}, doc_id="d1")
    db.engine.execute(f"UPDATE _documents SET data = {DAMAGED}")
    errors = []

    def read():
        try:
            db.docs.find("notes")
        except Exception as e:
            errors.append(e)

    thread = threading.Thread(target=read)
    thread.start()
    thread.join()
    assert len(errors) == 1 and isinstance(errors[0], StoredTextError)


@pytest.mark.parametrize(
    ("damage", "query"),
    [
        (
            f"UPDATE _documents SET data = {DAMAGED}",
            {"type": "document", "action": "find", "collection": "notes"},
        ),
        (
            f"UPDATE _kv SET value = {DAMAGED}",
            {"type": "kv", "action": "get", "key": "k"},
        ),
        (
            f"UPDATE items SET name = {DAMAGED}",
            {"type": "sql", "action": "select", "table": "items"},
        ),
    ],
)
def test_the_planner_raises_it_rather_than_report_it(db, damage, query):
    # It was reported as success=False with the stored text as the error: the
    # client's fault, and POST /ebot/query answered 400 with it.
    db.docs.insert("notes", {"secret": "card 4111"}, doc_id="d1")
    db.kv.set("k", "card 4111")
    db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    db.sql.insert("items", {"id": 1, "name": "card 4111"})
    db.engine.execute(damage)
    with pytest.raises(StoredTextError):
        QueryPlanner(db).execute(QueryParser().parse(query))


def test_a_query_at_fault_is_still_reported(db):
    result = QueryPlanner(db).execute(
        QueryParser().parse({"type": "sql", "action": "select", "table": "nosuchtable"})
    )
    assert result.success is False
    assert "nosuchtable" in result.error
