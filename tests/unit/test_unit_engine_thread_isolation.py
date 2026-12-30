"""StorageEngine on a file shared by several threads.

The existing thread tests cover a ":memory:" engine (memdb has no WAL, so a
reader waits for a writer) and close() across threads. On a file engine each
thread has its own connection, which promises more: a reader is not blocked
by another thread's open write transaction and sees the data as it was
before it, a transaction belongs to the thread that began it, and writers
from many threads are serialized by the lock without losing an update.
"""

import threading
from collections.abc import Callable
from typing import Any

import pytest

from edb.core.engine import StorageEngine


@pytest.fixture
def engine(tmp_path):
    eng = StorageEngine(str(tmp_path / "shared.db"))
    eng.execute("CREATE TABLE t (v INTEGER)")
    yield eng
    eng.close()


def _in_thread(fn: Callable[[], Any], timeout: float = 10.0) -> Any:
    """Run fn on a new thread and return its result, or raise its error."""
    result: list[Any] = []
    errors: list[BaseException] = []

    def run():
        try:
            result.append(fn())
        except BaseException as e:
            errors.append(e)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "the thread did not finish"
    if errors:
        raise errors[0]
    return result[0]


def _values(engine):
    return [row["v"] for row in engine.fetchall("SELECT v FROM t ORDER BY v")]


def test_each_thread_has_its_own_connection_and_keeps_it(engine):
    mine = engine.conn
    theirs = _in_thread(lambda: (engine.conn, engine.conn))
    assert theirs[0] is theirs[1]
    assert theirs[0] is not mine
    assert engine.conn is mine


def test_a_reader_is_not_blocked_by_an_open_write_transaction(engine):
    engine.execute("INSERT INTO t VALUES (1)")
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (2)")
    try:
        # The other thread reads at once, from before the transaction.
        assert _in_thread(lambda: _values(engine), timeout=2.0) == [1]
    finally:
        engine.execute("COMMIT")
    assert _in_thread(lambda: _values(engine)) == [1, 2]


def test_a_transaction_belongs_to_the_thread_that_began_it(engine):
    engine.execute("BEGIN")
    try:
        assert engine.conn.in_transaction
        assert _in_thread(lambda: engine.conn.in_transaction) is False
    finally:
        engine.rollback()


def test_rollback_on_one_thread_keeps_another_threads_commit(engine):
    _in_thread(lambda: engine.execute("INSERT INTO t VALUES (1)"))
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (2)")
    engine.rollback()
    assert _values(engine) == [1]


def test_commit_on_another_thread_does_not_commit_this_threads_transaction(engine):
    engine.execute("BEGIN")
    engine.execute("INSERT INTO t VALUES (1)")

    def commit_elsewhere():
        engine.commit()
        return _values(engine)

    try:
        assert _in_thread(commit_elsewhere) == []
    finally:
        engine.rollback()
    assert _values(engine) == []


def test_a_writer_waits_for_another_threads_write_transaction(engine):
    engine.execute("BEGIN IMMEDIATE")
    engine.execute("INSERT INTO t VALUES (1)")
    started = threading.Event()
    errors: list[BaseException] = []

    def write():
        started.set()
        try:
            engine.execute("INSERT INTO t VALUES (2)")
        except BaseException as e:
            errors.append(e)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        started.wait()
        writer.join(timeout=0.2)
        # Waiting on the busy timeout, not failing at once.
        assert writer.is_alive()
    finally:
        engine.execute("COMMIT")
    writer.join(timeout=10)
    assert not writer.is_alive()
    assert errors == []
    assert _values(engine) == [1, 2]


def test_autocommit_writes_from_many_threads_all_land(engine):
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def write(n):
        try:
            barrier.wait()
            for i in range(25):
                engine.execute("INSERT INTO t VALUES (?)", (n * 100 + i,))
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert _values(engine) == sorted(n * 100 + i for n in range(8) for i in range(25))


def test_read_modify_write_transactions_from_many_threads_lose_no_update(engine):
    engine.execute("INSERT INTO t VALUES (0)")
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def increment():
        try:
            barrier.wait()
            for _ in range(20):
                engine.execute("BEGIN IMMEDIATE")
                try:
                    current = engine.fetchone("SELECT v FROM t")["v"]
                    engine.execute("UPDATE t SET v = ?", (current + 1,))
                    engine.execute("COMMIT")
                except BaseException:
                    engine.rollback()
                    raise
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=increment) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert _values(engine) == [6 * 20]


def test_a_table_created_on_one_thread_is_seen_by_another(engine):
    _in_thread(lambda: engine.execute("CREATE TABLE other (x TEXT)"))
    assert engine.table_exists("other")
    assert _in_thread(lambda: engine.table_exists("other")) is True
