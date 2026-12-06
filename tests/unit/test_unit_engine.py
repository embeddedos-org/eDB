"""Unit tests for edb.core.engine — StorageEngine (#88 coverage drive).

Whole-module slice: engine.py measured 6 missed statements /
89.55% at 41419d70 (unit scope) — rollback(), backup()'s
in-memory guard, table_exists(), __repr__ and the .engine
self-reference property had no unit coverage, and close()'s
no-connection branch was unexercised. These tests use real
SQLite databases (in-memory and tmp_path files), mirroring
test_unit_document.py's approach.

Behaviour pinned as the code implements it:

- rollback() delegates to the connection: rows written inside
  an explicit BEGIN are discarded; a rollback with no open
  transaction is a silent no-op.
- commit() is a no-op while an explicit transaction is open
  (it returns early and the transaction stays open); outside
  one it commits.
- backup() refuses an in-memory engine with ValueError, and
  for a file-backed engine copies the live data to the
  destination file via SQLite's online backup API.
- table_exists() answers from sqlite_master: True only for a
  table that exists.
- close() with no live connection (already closed) is a
  silent no-op; a closed engine lazily reopens on next use.
- repr is exactly StorageEngine(path=<repr of path>) and the
  .engine property returns the engine itself.
"""

import gc
import sqlite3
import threading
import weakref

import pytest

import edb.core.engine as engine_module
from edb.core.database import Database
from edb.core.engine import StorageEngine
from edb.core.keyvalue import KeyValueStore


@pytest.fixture
def mem():
    engine = StorageEngine(":memory:")
    yield engine
    engine.close()


@pytest.fixture
def file_engine(tmp_path):
    engine = StorageEngine(str(tmp_path / "main.db"))
    yield engine
    engine.close()


def test_rollback_discards_uncommitted_rows(mem):
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.execute("BEGIN")
    mem.execute("INSERT INTO t VALUES (1)")
    mem.rollback()
    assert mem.fetchall("SELECT v FROM t") == []


def test_rollback_without_transaction_is_noop(mem):
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.rollback()  # must not raise
    assert mem.table_exists("t")


def test_commit_inside_explicit_transaction_stays_open(mem):
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.execute("BEGIN")
    mem.execute("INSERT INTO t VALUES (1)")
    mem.commit()  # early return: still inside the transaction
    assert mem.conn.in_transaction
    mem.rollback()
    assert mem.fetchall("SELECT v FROM t") == []


def test_backup_memory_engine_raises(mem, tmp_path):
    with pytest.raises(ValueError, match="in-memory"):
        mem.backup(str(tmp_path / "out.db"))


def test_backup_file_engine_copies_data(file_engine, tmp_path):
    file_engine.execute("CREATE TABLE t (v INTEGER)")
    file_engine.execute("INSERT INTO t VALUES (42)")
    dest = str(tmp_path / "backup.db")
    file_engine.backup(dest)
    check = sqlite3.connect(dest)
    try:
        rows = check.execute("SELECT v FROM t").fetchall()
    finally:
        check.close()
    assert rows == [(42,)]


def test_table_exists_true_and_false(mem):
    assert mem.table_exists("t") is False
    mem.execute("CREATE TABLE t (v INTEGER)")
    assert mem.table_exists("t") is True


def test_fetchall_returns_all_rows(mem):
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.executemany("INSERT INTO t VALUES (?)", [(1,), (2,)])
    rows = mem.fetchall("SELECT v FROM t ORDER BY v")
    assert [row[0] for row in rows] == [1, 2]


def test_close_without_connection_is_noop(mem):
    mem.close()
    mem.close()  # _local.conn is None now: silent no-op
    # a closed engine lazily reopens on next use
    assert mem.table_exists("anything") is False


def test_repr_format(mem, file_engine, tmp_path):
    assert repr(mem) == "StorageEngine(path=':memory:')"
    expected = f"StorageEngine(path={str(tmp_path / 'main.db')!r})"
    assert repr(file_engine) == expected


def test_engine_property_is_self_reference(mem):
    assert mem.engine is mem


def _in_thread(fn):
    """Run fn in a new thread and return its result, or the exception it raised."""
    result = []

    def run():
        try:
            result.append(fn())
        except Exception as e:
            result.append(e)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    return result[0]


def test_memory_database_is_shared_between_threads(mem):
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.execute("INSERT INTO t VALUES (1)")
    rows = _in_thread(lambda: mem.fetchall("SELECT v FROM t"))
    assert [row[0] for row in rows] == [1]


def test_memory_transaction_keeps_other_threads_writes_out():
    db = Database(":memory:")
    try:
        about_to_write = threading.Event()

        def write_other():
            about_to_write.set()
            db.kv.set("other", 1)

        writer = threading.Thread(target=write_other)
        with pytest.raises(RuntimeError), db.transaction():
            db.kv.set("mine", 1)
            writer.start()
            about_to_write.wait()
            writer.join(timeout=0.2)
            # The writer waits for the transaction instead of joining it.
            assert writer.is_alive()
            raise RuntimeError("roll back")
        writer.join()
        assert db.kv.get("mine") is None
        assert db.kv.get("other") == 1
    finally:
        db.close()


def test_memory_database_runs_transactions_from_many_threads():
    db = Database(":memory:")
    errors = []

    def write_batches(n):
        for i in range(20):
            try:
                db.kv.set_many({f"{n}-{i}-{j}": j for j in range(5)})
            except Exception as e:
                errors.append(e)

    threads = [threading.Thread(target=write_batches, args=(n,)) for n in range(8)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert len(db.kv.list_keys("")) == 8 * 20 * 5
    finally:
        db.close()


def test_memory_reader_waits_for_an_open_write_transaction():
    # memdb has no WAL, so unlike a file database a reader waits for the writer.
    db = Database(":memory:")
    db.kv.set("a", 1)
    result = {}
    about_to_read = threading.Event()

    def read():
        about_to_read.set()
        result["value"] = db.kv.get("a")

    reader = threading.Thread(target=read)
    try:
        with db.transaction():
            db.kv.set("b", 2)
            reader.start()
            about_to_read.wait()
            reader.join(timeout=0.2)
            assert reader.is_alive()
        reader.join()
        assert result["value"] == 1
    finally:
        db.close()


def test_memory_reader_gives_up_after_the_busy_timeout():
    # The write transaction stays open until the reader has finished, so the
    # reader's wait always runs out. The reader connects before the transaction
    # starts, and cuts its busy timeout to 0.1 s so the test does not wait 5 s.
    db = Database(":memory:")
    db.kv.set("a", 1)
    connected, in_transaction = threading.Event(), threading.Event()
    result = []

    def read():
        db.engine.conn.execute("PRAGMA busy_timeout = 100")
        connected.set()
        in_transaction.wait()
        try:
            result.append(db.kv.get("a"))
        except Exception as e:
            result.append(e)

    reader = threading.Thread(target=read)
    try:
        reader.start()
        connected.wait()
        with db.transaction():
            db.kv.set("b", 2)
            in_transaction.set()
            # Bounded, so a reader that never gives up fails the test instead of
            # hanging it: leaving the block rolls back and releases the reader.
            reader.join(timeout=30)
            assert not reader.is_alive(), "reader never gave up"
        assert isinstance(result[0], sqlite3.OperationalError), result[0]
        assert "database is locked" in str(result[0])
    finally:
        reader.join(timeout=5)
        db.close()


def test_memory_engine_without_memdb_raises_a_clear_error(monkeypatch):
    def no_memdb(*args, **kwargs):
        raise sqlite3.OperationalError("no such vfs: memdb")

    monkeypatch.setattr(sqlite3, "connect", no_memdb)
    with pytest.raises(RuntimeError, match=r"SQLite 3\.36 or newer"):
        StorageEngine(":memory:")


def test_other_connection_errors_are_not_rewritten(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        StorageEngine(str(tmp_path))  # a directory cannot be opened as a database


def test_close_closes_connections_opened_by_other_threads(file_engine):
    conns = [_in_thread(lambda: file_engine.conn) for _ in range(3)]
    file_engine.close()
    for conn in conns:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


def test_a_thread_opens_a_new_connection_after_close(file_engine):
    file_engine.execute("CREATE TABLE t (v INTEGER)")
    inserted, closed = threading.Event(), threading.Event()
    result = []

    def worker():
        file_engine.execute("INSERT INTO t VALUES (1)")
        inserted.set()
        closed.wait()
        # Same thread, after close(): it must open a new connection, not reuse the closed one.
        try:
            result.append(file_engine.fetchall("SELECT v FROM t"))
        except Exception as e:
            result.append(e)

    thread = threading.Thread(target=worker)
    thread.start()
    inserted.wait()
    file_engine.close()
    closed.set()
    thread.join()
    assert not isinstance(result[0], Exception), result[0]
    assert [row[0] for row in result[0]] == [1]


# eDB#267: a ROLLBACK that fails can leave the connection inside its transaction,
# where commit() does nothing, so every later write looked saved and was lost.
@pytest.fixture
def failing_rollback(monkeypatch):
    """Make the next connection rollback fail once, as a locked database does."""
    real = engine_module._Connection.rollback
    left = [1]

    def rollback(self):
        if left[0]:
            left[0] -= 1
            raise sqlite3.OperationalError("database is locked")
        return real(self)

    monkeypatch.setattr(engine_module._Connection, "rollback", rollback)
    return left


def _rows_seen_by_another_connection(path, table="t", column="v"):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute(f"SELECT {column} FROM {table} ORDER BY 1")]
    finally:
        conn.close()


def test_a_failed_rollback_does_not_lose_later_writes(file_engine, failing_rollback, tmp_path):
    file_engine.execute("CREATE TABLE t (v INTEGER)")
    file_engine.execute("BEGIN")
    file_engine.execute("INSERT INTO t VALUES (1)")
    with pytest.raises(sqlite3.OperationalError):
        file_engine.rollback()
    assert not file_engine.conn.in_transaction
    file_engine.execute("INSERT INTO t VALUES (2)")
    file_engine.commit()
    # Row 1 was in the transaction that could not be rolled back: closing the
    # stuck connection rolled it back. Row 2 was written on a new connection.
    assert _rows_seen_by_another_connection(str(tmp_path / "main.db")) == [2]


def test_a_failed_rollback_keeps_the_last_connection_of_a_memory_database(
    mem, failing_rollback, caplog
):
    # Closing it would free the database, so it is kept, with a warning, and the
    # error raised.
    mem.execute("CREATE TABLE t (v INTEGER)")
    mem.execute("INSERT INTO t VALUES (1)")
    mem.execute("BEGIN")
    mem.execute("INSERT INTO t VALUES (2)")
    kept = mem.conn
    with pytest.raises(sqlite3.OperationalError):
        mem.rollback()
    assert mem.conn is kept
    assert mem.conn.in_transaction
    assert "Kept the last connection" in caplog.text
    mem.rollback()
    assert [row[0] for row in mem.fetchall("SELECT v FROM t")] == [1]


def test_a_failed_savepoint_rollback_does_not_lose_later_writes(tmp_path, monkeypatch):
    path = str(tmp_path / "db.db")
    db = Database(path)
    try:
        db.engine.execute("CREATE TABLE t (v INTEGER)")
        real = engine_module._Connection.execute

        def execute(self, sql, *args):
            if sql.startswith("ROLLBACK TO"):
                raise sqlite3.OperationalError("database is locked")
            return real(self, sql, *args)

        monkeypatch.setattr(engine_module._Connection, "execute", execute)
        with pytest.raises(sqlite3.OperationalError), db.transaction():
            db.engine.execute("INSERT INTO t VALUES (1)")
            raise ValueError("fails inside the transaction")
        monkeypatch.undo()
        assert not db.engine.conn.in_transaction
        db.engine.execute("INSERT INTO t VALUES (2)")
        db.engine.commit()
        assert _rows_seen_by_another_connection(path) == [2]
    finally:
        db.close()


def test_a_failed_nested_savepoint_rollback_leaves_the_enclosing_transaction(tmp_path, monkeypatch):
    # The connection belongs to the enclosing transaction, so a nested one that
    # cannot roll back leaves it open; the enclosing one then rolls everything
    # back, and its caller gets the original error.
    path = str(tmp_path / "db.db")
    db = Database(path)
    try:
        db.engine.execute("CREATE TABLE t (v INTEGER)")
        real = engine_module._Connection.execute
        failed: list[str] = []

        def execute(self, sql, *args):
            if sql.startswith("ROLLBACK TO") and not failed:
                failed.append(sql)
                raise sqlite3.OperationalError("database is locked")
            return real(self, sql, *args)

        monkeypatch.setattr(engine_module._Connection, "execute", execute)
        with pytest.raises(sqlite3.OperationalError, match="locked"), db.transaction():
            db.engine.execute("INSERT INTO t VALUES (1)")
            with db.transaction():
                db.engine.execute("INSERT INTO t VALUES (2)")
                raise ValueError("fails inside the nested transaction")
        monkeypatch.undo()
        assert not db.engine.conn.in_transaction
        db.engine.execute("INSERT INTO t VALUES (3)")
        db.engine.commit()
        assert _rows_seen_by_another_connection(path) == [3]
    finally:
        db.close()


def test_a_failed_nested_savepoint_release_keeps_the_enclosing_writes(tmp_path, monkeypatch):
    # The nested work was rolled back; only releasing its savepoint failed. The
    # enclosing transaction carries on and commits its own writes.
    path = str(tmp_path / "db.db")
    db = Database(path)
    try:
        db.engine.execute("CREATE TABLE t (v INTEGER)")
        real = engine_module._Connection.execute
        rolled_back: list[str] = []

        def execute(self, sql, *args):
            if sql.startswith("ROLLBACK TO"):
                rolled_back.append(sql)
            elif sql.startswith("RELEASE") and len(rolled_back) == 1:
                rolled_back.append(sql)
                raise sqlite3.OperationalError("database is locked")
            return real(self, sql, *args)

        monkeypatch.setattr(engine_module._Connection, "execute", execute)
        with db.transaction():
            db.engine.execute("INSERT INTO t VALUES (1)")
            with pytest.raises(sqlite3.OperationalError), db.transaction():
                db.engine.execute("INSERT INTO t VALUES (2)")
                raise ValueError("fails inside the nested transaction")
            db.engine.execute("INSERT INTO t VALUES (3)")
        monkeypatch.undo()
        assert _rows_seen_by_another_connection(path) == [1, 3]
    finally:
        db.close()


def test_a_failed_engine_rollback_inside_a_transaction_is_reported(tmp_path, monkeypatch):
    # StorageEngine.rollback() discards the connection the transaction holds.
    # The block then reports that its work was rolled back, instead of failing
    # on the closed connection or reporting success, and an error already on
    # its way out reaches the caller unchanged.
    path = str(tmp_path / "db.db")
    db = Database(path)
    try:
        db.engine.execute("CREATE TABLE t (v INTEGER)")

        def rollback(self):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(engine_module._Connection, "rollback", rollback)
        with (
            pytest.raises(sqlite3.OperationalError, match="outside this transaction"),
            db.transaction(),
        ):
            db.engine.execute("INSERT INTO t VALUES (1)")
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                db.engine.rollback()
        with pytest.raises(sqlite3.OperationalError, match="locked"), db.transaction():
            db.engine.execute("INSERT INTO t VALUES (2)")
            db.engine.rollback()
        monkeypatch.undo()
        assert not db.engine.conn.in_transaction
        db.engine.execute("INSERT INTO t VALUES (3)")
        db.engine.commit()
        assert _rows_seen_by_another_connection(path) == [3]
    finally:
        db.close()


def test_the_transaction_check_does_not_open_a_connection(tmp_path, monkeypatch):
    # transaction() checks its connection without opening a new one, so a
    # failure to reconnect cannot replace the error on its way out.
    path = str(tmp_path / "db.db")
    db = Database(path)
    try:
        db.engine.execute("CREATE TABLE t (v INTEGER)")

        def rollback(self):
            raise sqlite3.OperationalError("database is locked")

        def connect(*args, **kwargs):
            raise sqlite3.OperationalError("unable to open database file")

        monkeypatch.setattr(engine_module._Connection, "rollback", rollback)
        with pytest.raises(sqlite3.OperationalError, match="locked"), db.transaction():
            db.engine.execute("INSERT INTO t VALUES (1)")
            monkeypatch.setattr(engine_module.sqlite3, "connect", connect)
            db.engine.rollback()
        assert db.engine.current_conn is None
        monkeypatch.undo()
        assert _rows_seen_by_another_connection(path) == []
    finally:
        db.close()


def test_current_conn_never_opens_a_connection(tmp_path):
    engine = StorageEngine(str(tmp_path / "db.db"))
    try:
        conn = engine.conn
        assert engine.current_conn is conn
        engine.discard_connection()
        assert engine.current_conn is None
        conn = engine.conn
        engine.close()
        assert engine.current_conn is None
    finally:
        engine.close()


def test_discarding_the_keeper_hands_a_memory_database_to_another_connection():
    # A ":memory:" database lives while a connection to it is open, and _keeper
    # is the one the engine holds on to. If the thread whose connection is the
    # keeper discards it while another connection is open, that one becomes the
    # keeper, so the database survives when nothing else holds it.
    engine = StorageEngine(":memory:")
    try:
        engine.execute("CREATE TABLE t (v INTEGER)")
        engine.execute("INSERT INTO t VALUES (1)")
        first = engine.conn
        assert engine._keeper is first
        opened = []
        worker = threading.Thread(target=lambda: opened.append(engine.conn))
        worker.start()
        worker.join()
        assert opened, "the worker thread did not open a connection"
        engine.discard_connection()
        assert engine._keeper is opened[0]
        with pytest.raises(sqlite3.ProgrammingError):
            first.execute("SELECT 1")
        engine.discard_connection()  # no connection on this thread: nothing to do
        opened.clear()
        # The read below can fail only if _conns holds connections weakly.
        assert isinstance(engine._conns, weakref.WeakSet)
        gc.collect()  # the worker's connection is now held only by the engine
        assert [row[0] for row in engine.fetchall("SELECT v FROM t")] == [1]
    finally:
        engine.close()


def test_kv_writes_after_a_failed_set_many_rollback_are_saved(file_engine, monkeypatch, tmp_path):
    # set_many() rolls back through the engine, so a failing ROLLBACK there no
    # longer leaves the store writing into a transaction that is never committed.
    kv = KeyValueStore(file_engine)
    kv.set("before", 1)
    real_execute = engine_module._Connection.execute
    real_rollback = engine_module._Connection.rollback
    # Fail the INSERT, then the rollback once, whether it is sent as a
    # "ROLLBACK" statement or through the connection's rollback().
    fail = {"INSERT": 1, "ROLLBACK": 1}

    def execute(self, sql, *args):
        for word in ("INSERT", "ROLLBACK"):
            if sql.startswith(word) and fail[word]:
                fail[word] -= 1
                raise sqlite3.OperationalError("database is locked")
        return real_execute(self, sql, *args)

    def rollback(self):
        if fail["ROLLBACK"]:
            fail["ROLLBACK"] -= 1
            raise sqlite3.OperationalError("database is locked")
        return real_rollback(self)

    monkeypatch.setattr(engine_module._Connection, "execute", execute)
    monkeypatch.setattr(engine_module._Connection, "rollback", rollback)
    with pytest.raises(sqlite3.OperationalError):
        kv.set_many({"a": 1})
    monkeypatch.undo()
    kv.set("important", "must-persist")
    keys = _rows_seen_by_another_connection(str(tmp_path / "main.db"), "_kv", "key")
    assert keys == ["before", "important"]
