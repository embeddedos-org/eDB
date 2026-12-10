"""Audit writers on separate connections keep one chain (eDB#399).

Each process (uvicorn --workers N, or an edb command) has its own AuditLogger
and connection, and the logger's thread lock does not reach the others. Two
writers could both read the same newest hash, and both entries chained to it,
so verify_chain() reported the log as tampered. Two loggers on two engines
here stand in for two processes.
"""

import sqlite3
import threading

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AuditLogger


@pytest.fixture
def two_writers(tmp_path):
    path = str(tmp_path / "audit.db")
    first = AuditLogger(StorageEngine(path))
    second = AuditLogger(StorageEngine(path))
    return first, second


def test_a_writer_that_read_the_newest_hash_is_not_overtaken(two_writers):
    first, second = two_writers
    first.log(event_type="auth", action="login", user_id="u0")
    read_hash = threading.Event()
    second_done = threading.Event()
    real_get_last_hash = first._get_last_hash

    def get_last_hash_then_pause():
        # The first writer has read the newest hash; give the second writer
        # time to write before the first inserts its entry.
        value = real_get_last_hash()
        read_hash.set()
        second_done.wait(timeout=1.0)
        return value

    first._get_last_hash = get_last_hash_then_pause  # type: ignore[method-assign]

    def second_writer():
        read_hash.wait(timeout=5.0)
        second.log(event_type="auth", action="login", user_id="u2")
        second_done.set()

    thread = threading.Thread(target=second_writer)
    thread.start()
    first.log(event_type="auth", action="login", user_id="u1")
    thread.join(timeout=10.0)

    assert not thread.is_alive()
    assert first.count() == 3
    # The second writer waited for the first's entry and chained to it.
    assert [e["user_id"] for e in reversed(first.get_logs())] == ["u0", "u1", "u2"]
    assert first.verify_chain()[0] is True


def test_many_writers_on_separate_connections_keep_one_chain(tmp_path):
    path = str(tmp_path / "audit.db")
    AuditLogger(StorageEngine(path))
    start = threading.Barrier(4)
    errors = []

    def writer(n):
        audit = AuditLogger(StorageEngine(path))
        start.wait()
        try:
            for i in range(50):
                audit.log(event_type="auth", action="login", user_id=f"w{n}-{i}")
        except Exception as e:  # reported below, rather than as a short count
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60.0)

    assert errors == []
    audit = AuditLogger(StorageEngine(path))
    assert audit.count() == 200
    assert audit.verify_chain()[0] is True


def test_an_entry_in_a_callers_transaction_is_committed_by_the_caller(tmp_path):
    engine = StorageEngine(str(tmp_path / "audit.db"))
    audit = AuditLogger(engine)
    engine.execute("BEGIN")
    audit.log(event_type="auth", action="login", user_id="u1")
    # Still the caller's transaction: log() neither committed nor ended it.
    assert engine.conn.in_transaction
    engine.execute("ROLLBACK")
    assert audit.count() == 0
    engine.execute("BEGIN")
    audit.log(event_type="auth", action="login", user_id="u1")
    engine.execute("COMMIT")
    assert audit.count() == 1
    assert audit.verify_chain()[0] is True


def test_a_failed_write_leaves_no_transaction_open(tmp_path, monkeypatch):
    engine = StorageEngine(str(tmp_path / "audit.db"))
    audit = AuditLogger(engine)

    def fail(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(audit, "_hash", fail)
    with pytest.raises(KeyboardInterrupt):
        audit.log(event_type="auth", action="login", user_id="u1")
    assert not engine.conn.in_transaction
    monkeypatch.undo()
    audit.log(event_type="auth", action="login", user_id="u2")
    assert audit.count() == 1
    assert audit.verify_chain()[0] is True


def test_a_failed_rollback_does_not_replace_the_error(tmp_path, monkeypatch):
    engine = StorageEngine(str(tmp_path / "audit.db"))
    audit = AuditLogger(engine)
    real_rollback = engine.rollback

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    def rollback_fails():
        real_rollback()
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(audit, "_hash", interrupted)
    monkeypatch.setattr(engine, "rollback", rollback_fails)
    with pytest.raises(KeyboardInterrupt):
        audit.log(event_type="auth", action="login", user_id="u1")
    assert not engine.conn.in_transaction
