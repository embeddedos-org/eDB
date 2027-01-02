# SPDX-License-Identifier: MIT
"""execute_raw(): which statements it wraps in a transaction, and what it leaves behind.

RelationalStore.execute_raw() runs most statements inside its own BEGIN/COMMIT
(or a savepoint of the caller's transaction) so a failed RETURNING read is
undone (eDB#416). VACUUM, ATTACH, DETACH, PRAGMA and transaction control are
matched by _UNWRAPPED and run bare, because SQLite refuses or changes them
inside a transaction. tests/unit/test_unit_execute_raw_returning.py checks
upper-case BEGIN and VACUUM; these check PRAGMA and SAVEPOINT/RELEASE, the
match's case-insensitivity and leading whitespace, and the state left after a plain
write fails or succeeds with and without a caller's transaction.
"""

import sqlite3

import pytest

from edb.core.database import Database


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "raw.db")


@pytest.fixture
def db(path):
    database = Database(path)
    database.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT UNIQUE)")
    database.sql.insert("items", {"id": 1, "name": "a"})
    yield database
    database.close()


def _names_seen_by_another_connection(path):
    other = sqlite3.connect(path, timeout=0.1)
    try:
        return [r[0] for r in other.execute("SELECT name FROM items ORDER BY id")]
    finally:
        other.close()


def test_lower_case_vacuum_with_leading_whitespace_runs_unwrapped(db):
    # Wrapped in BEGIN, SQLite refuses: "cannot VACUUM from within a transaction".
    db.sql.execute_raw("  \n\tvacuum")
    assert db.engine.conn.in_transaction is False


def test_a_journal_mode_change_runs_unwrapped(db):
    # The engine opens files in WAL mode; leaving WAL is refused inside a
    # transaction ("cannot change out of wal mode from within a transaction").
    result = db.sql.execute_raw("pragma journal_mode = delete")
    assert result.rows == [{"journal_mode": "delete"}]
    assert db.engine.conn.in_transaction is False


def test_savepoint_and_release_from_the_caller_run_unwrapped(db, path):
    db.sql.execute_raw("savepoint mine")
    assert db.engine.conn.in_transaction is True
    db.engine.execute("INSERT INTO items (id, name) VALUES (2, 'b')")
    db.sql.execute_raw("release savepoint mine")
    assert db.engine.conn.in_transaction is False
    assert _names_seen_by_another_connection(path) == ["a", "b"]


def test_a_failed_write_leaves_no_transaction_open_and_earlier_rows_intact(db, path):
    with pytest.raises(sqlite3.IntegrityError):
        db.sql.execute_raw("INSERT INTO items (id, name) VALUES (2, 'a')")
    assert db.engine.conn.in_transaction is False
    # The connection still writes and commits normally afterwards.
    db.sql.execute_raw("INSERT INTO items (id, name) VALUES (2, 'b')")
    assert _names_seen_by_another_connection(path) == ["a", "b"]


def test_a_successful_write_outside_a_transaction_is_committed(db, path):
    result = db.sql.execute_raw("UPDATE items SET name = ? WHERE id = ?", ("z", 1))
    assert result.affected_rows == 1
    assert db.engine.conn.in_transaction is False
    assert _names_seen_by_another_connection(path) == ["z"]


def test_inside_a_callers_transaction_a_successful_write_is_left_to_the_caller(db, path):
    db.engine.execute("BEGIN IMMEDIATE")
    db.sql.execute_raw("INSERT INTO items (id, name) VALUES (2, 'b')")
    # Not committed by execute_raw(): still pending, and the caller's
    # rollback takes it away.
    assert db.engine.conn.in_transaction is True
    db.engine.rollback()
    assert _names_seen_by_another_connection(path) == ["a"]


def test_a_multi_row_update_reports_every_row_changed(db):
    db.sql.insert_many("items", [{"id": 2, "name": "b"}, {"id": 3, "name": "c"}])
    result = db.sql.execute_raw("UPDATE items SET name = name || '!' WHERE id >= ?", (2,))
    assert result.affected_rows == 2
    assert result.rows == []


def test_a_select_with_no_rows_still_reports_its_columns(db):
    result = db.sql.execute_raw("SELECT id, name AS label FROM items WHERE id = ?", (99,))
    assert result.rows == []
    assert result.columns == ["id", "label"]
