"""A raw write whose rows cannot be read is undone, not committed (eDB#416).

A RETURNING write applies each row as the statement steps. The rows were read
after the commit, so a read that failed (stored text that is not UTF-8, #406)
was reported as an error while the change was already committed: another
connection then saw a write the caller had been told failed.
"""

import sqlite3

import pytest

from edb.core.database import Database
from edb.core.engine import StoredTextError

# Stored text '\xff' is not valid UTF-8, so reading it back raises StoredTextError.
DAMAGED_NAME = "CAST(X'FF' AS TEXT)"


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "raw.db")


@pytest.fixture
def db(path):
    database = Database(path)
    database.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, n INT)")
    database.sql.insert("items", {"id": 1, "name": "x", "n": 0})
    database.engine.execute(f"UPDATE items SET name = {DAMAGED_NAME}")
    database.engine.commit()
    yield database
    database.close()


def _n_seen_by_another_connection(path):
    other = sqlite3.connect(path, timeout=0.1)
    try:
        return other.execute("SELECT n FROM items").fetchone()[0]
    finally:
        other.close()


def test_a_returning_write_that_fails_to_read_is_not_committed(db, path):
    with pytest.raises(StoredTextError):
        db.sql.execute_raw("UPDATE items SET n = 5 RETURNING name")
    assert _n_seen_by_another_connection(path) == 0


def test_the_connection_is_free_after_the_failed_write(db, path):
    with pytest.raises(StoredTextError):
        db.sql.execute_raw("UPDATE items SET n = 5 RETURNING name")
    assert db.engine.conn.in_transaction is False
    db.sql.insert("items", {"id": 2, "name": "later", "n": 0})
    assert _n_seen_by_another_connection(path) == 0


def test_a_returning_write_that_reads_cleanly_is_committed(path):
    database = Database(path)
    try:
        database.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, n INT)")
        database.sql.insert("items", {"id": 1, "name": "x", "n": 0})
        result = database.sql.execute_raw("UPDATE items SET n = 5 RETURNING name")
        assert result.rows == [{"name": "x"}]
        assert _n_seen_by_another_connection(path) == 5
    finally:
        database.close()


def test_inside_a_callers_transaction_only_the_failed_statement_is_undone(db, path):
    db.engine.execute("BEGIN IMMEDIATE")
    db.engine.execute("UPDATE items SET n = 7 WHERE id = 1")
    with pytest.raises(StoredTextError):
        db.sql.execute_raw("UPDATE items SET n = 5 RETURNING name")
    # The caller's earlier write is still pending, and the failed one is gone.
    assert db.engine.conn.in_transaction is True
    db.engine.execute("COMMIT")
    assert _n_seen_by_another_connection(path) == 7


def test_transaction_control_still_runs_as_before(db):
    # The API refuses a raw BEGIN after it runs and rolls back (routes/sql.py);
    # wrapping it in our own transaction would fail it first.
    db.sql.execute_raw("BEGIN")
    assert db.engine.conn.in_transaction is True
    db.engine.rollback()


def test_vacuum_still_runs_outside_a_transaction(db):
    # VACUUM cannot run inside a transaction, so it must not be wrapped.
    db.sql.execute_raw("VACUUM")
    assert db.engine.conn.in_transaction is False


# A comment before the statement must not change how it runs (eDB#446), nor
# an empty statement: SQLite skips a ";" before the statement the same way.
LEADING_COMMENTS = [
    "/* tidy */ ",
    "-- tidy\n",
    "  /* a */\n-- b\n/* c * d */\t",
    "/**/",
    ";",
    "; ;\n",
    ";/* a */;-- b\n;",
    "\ufeff",
    "\ufeff-- a\n;\ufeff ",
]


@pytest.mark.parametrize("comment", LEADING_COMMENTS)
def test_vacuum_after_a_comment_still_runs_outside_a_transaction(db, comment):
    db.sql.execute_raw(comment + "VACUUM")
    assert db.engine.conn.in_transaction is False


@pytest.mark.parametrize("comment", LEADING_COMMENTS)
def test_a_pragma_after_a_comment_takes_effect(db, comment):
    # Inside a transaction SQLite ignores this PRAGMA and reports no error.
    assert db.sql.execute_raw("PRAGMA foreign_keys").rows == [{"foreign_keys": 1}]
    db.sql.execute_raw(comment + "PRAGMA foreign_keys=OFF")
    assert db.sql.execute_raw("PRAGMA foreign_keys").rows == [{"foreign_keys": 0}]


@pytest.mark.parametrize("comment", LEADING_COMMENTS)
def test_transaction_control_after_a_comment_runs_as_before(db, comment):
    db.sql.execute_raw(comment + "BEGIN")
    assert db.engine.conn.in_transaction is True
    db.engine.rollback()


@pytest.mark.parametrize(
    "sql",
    [
        "/* VACUUM */ UPDATE items SET n = 9 WHERE id = 1 RETURNING n",
        "-- PRAGMA\nUPDATE items SET n = 9 WHERE id = 1 RETURNING n",
        ";UPDATE items SET n = 9 WHERE id = 1 RETURNING n",
    ],
)
def test_a_keyword_inside_the_comment_does_not_unwrap_the_statement(db, sql):
    # The write is still wrapped: it commits, and leaves no transaction open.
    assert db.sql.execute_raw(sql).rows == [{"n": 9}]
    assert db.engine.conn.in_transaction is False


def test_a_read_is_not_blocked_by_another_connections_write(db, path):
    # A read through execute_raw() must not take the write lock: while another
    # connection holds one, the read still answers (eDB#416 review).
    writer = sqlite3.connect(path, timeout=0.1, isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO items (id, name, n) VALUES (9, 'w', 0)")
        result = db.sql.execute_raw("SELECT id FROM items WHERE id = 1")
        assert result.rows == [{"id": 1}]
    finally:
        writer.execute("ROLLBACK")
        writer.close()


class _Recording:
    """Engine wrapper that records each statement it is asked to run."""

    def __init__(self, real):
        self._real = real
        self.seen = []

    def execute(self, sql, params=()):
        self.seen.append(sql.split()[0])
        return self._real.execute(sql, params)

    def commit(self):
        return self._real.commit()

    def rollback(self):
        return self._real.rollback()

    def owning(self):
        return self._real.owning()

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_a_failed_call_inside_a_callers_transaction_releases_its_savepoint(db):
    db.engine.execute("BEGIN")
    recorder = _Recording(db.sql._e)
    db.sql._e = recorder
    try:
        for _ in range(3):
            with pytest.raises(StoredTextError):
                db.sql.execute_raw("UPDATE items SET n = 5 RETURNING name")
    finally:
        db.sql._e = recorder._real
    assert recorder.seen.count("SAVEPOINT") == 3
    assert recorder.seen.count("RELEASE") == 3
    db.engine.rollback()
