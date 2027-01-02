"""StorageEngine on a file: what survives close() and a reopen.

The existing engine tests check a file engine within one open engine. These
reopen the file with a new StorageEngine, as a restarted process would, and
check what the engine promises about the file itself: committed rows are on
disk, an open transaction is not, the parent directories are made, every new
connection is in WAL mode with foreign keys on, and rows read back as
sqlite3.Row with text decoded as UTF-8.
"""

import sqlite3
import threading

import pytest

from edb.core.engine import StorageEngine


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "data.db")


def _reopen_values(path):
    engine = StorageEngine(path)
    try:
        return [row["v"] for row in engine.fetchall("SELECT v FROM t ORDER BY v")]
    finally:
        engine.close()


def test_committed_rows_are_read_by_a_new_engine(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (v INTEGER)")
    engine.executemany("INSERT INTO t VALUES (?)", [(1,), (2,), (3,)])
    engine.commit()
    engine.close()

    assert _reopen_values(path) == [1, 2, 3]


def test_an_open_transaction_is_not_on_disk_after_close(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (v INTEGER)")
    engine.execute("INSERT INTO t VALUES (1)")
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (2)")
    # commit() inside an explicit BEGIN does nothing, so close() rolls it back.
    engine.commit()
    engine.close()

    assert _reopen_values(path) == [1]


def test_a_committed_explicit_transaction_is_on_disk(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (v INTEGER)")
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (7)")
    engine.execute("COMMIT")
    engine.close()

    assert _reopen_values(path) == [7]


def test_a_rolled_back_transaction_stays_out_after_reopen(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (v INTEGER)")
    engine.execute("INSERT INTO t VALUES (1)")
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (2)")
    engine.rollback()
    engine.close()

    assert _reopen_values(path) == [1]


def test_the_engine_creates_missing_parent_directories(tmp_path):
    nested = tmp_path / "a" / "b" / "c" / "deep.db"
    engine = StorageEngine(str(nested))
    try:
        engine.execute("CREATE TABLE t (v INTEGER)")
        assert nested.is_file()
    finally:
        engine.close()


def test_a_reopened_file_is_in_wal_mode_with_foreign_keys_on(path):
    StorageEngine(path).close()
    engine = StorageEngine(path)
    try:
        assert engine.fetchone("PRAGMA journal_mode")[0] == "wal"
        assert engine.fetchone("PRAGMA foreign_keys")[0] == 1
    finally:
        engine.close()


def test_foreign_keys_are_enforced_on_a_connection_opened_after_close(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    engine.execute("CREATE TABLE child (pid INTEGER REFERENCES parent(id))")
    engine.close()
    # The engine is reused after close(): this call opens a new connection.
    try:
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            engine.execute("INSERT INTO child VALUES (99)")
    finally:
        engine.close()


def test_foreign_keys_are_enforced_on_another_threads_connection(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    engine.execute("CREATE TABLE child (pid INTEGER REFERENCES parent(id))")
    errors: list[BaseException] = []

    def insert_orphan():
        try:
            engine.execute("INSERT INTO child VALUES (99)")
        except BaseException as e:
            errors.append(e)

    thread = threading.Thread(target=insert_orphan)
    thread.start()
    thread.join()
    try:
        assert len(errors) == 1
        assert isinstance(errors[0], sqlite3.IntegrityError)
        assert engine.fetchall("SELECT pid FROM child") == []
    finally:
        engine.close()


def test_rows_are_sqlite_rows_with_columns_by_name_after_reopen(path):
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (k TEXT, v INTEGER)")
    engine.execute("INSERT INTO t VALUES ('a', 1)")
    engine.close()

    engine = StorageEngine(path)
    try:
        row = engine.fetchone("SELECT k, v FROM t")
        assert isinstance(row, sqlite3.Row)
        assert (row["k"], row["v"]) == ("a", 1)
        assert row.keys() == ["k", "v"]
    finally:
        engine.close()


def test_fetchone_with_no_rows_is_none(path):
    engine = StorageEngine(path)
    try:
        engine.execute("CREATE TABLE t (v INTEGER)")
        assert engine.fetchone("SELECT v FROM t WHERE v = ?", (1,)) is None
    finally:
        engine.close()


def test_non_ascii_text_round_trips_through_a_reopen(path):
    texts = ["café", "Straße", "東京", "🙂", ""]
    engine = StorageEngine(path)
    engine.execute("CREATE TABLE t (s TEXT)")
    engine.executemany("INSERT INTO t VALUES (?)", [(s,) for s in texts])
    engine.close()

    engine = StorageEngine(path)
    try:
        assert [row["s"] for row in engine.fetchall("SELECT s FROM t ORDER BY rowid")] == texts
    finally:
        engine.close()


def test_two_engines_on_one_file_see_each_others_commits(path):
    first = StorageEngine(path)
    second = StorageEngine(path)
    try:
        first.execute("CREATE TABLE t (v INTEGER)")
        first.execute("INSERT INTO t VALUES (1)")
        assert [row["v"] for row in second.fetchall("SELECT v FROM t")] == [1]
        second.execute("INSERT INTO t VALUES (2)")
        assert [row["v"] for row in first.fetchall("SELECT v FROM t ORDER BY v")] == [1, 2]
    finally:
        first.close()
        second.close()
