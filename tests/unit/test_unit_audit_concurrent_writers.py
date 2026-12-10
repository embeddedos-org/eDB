"""Audit writers on separate connections keep one chain (eDB#399).

Each process (uvicorn --workers N, or an edb command) has its own AuditLogger
and connection, and the logger's thread lock does not reach the others. Two
writers could both read the same newest hash, and both entries chained to it,
so verify_chain() reported the log as tampered. Two loggers on two engines
here stand in for two processes.
"""

import logging
import sqlite3
import threading

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AuditLogger


def test_a_writer_that_read_the_newest_hash_is_not_overtaken(tmp_path):
    path = str(tmp_path / "audit.db")
    first = AuditLogger(StorageEngine(path))
    second_engine = StorageEngine(path)
    second = AuditLogger(second_engine)
    first.log(event_type="auth", action="login", user_id="u0")
    read_hash = threading.Event()
    # Set when the second writer reaches the write lock, or, without the lock
    # (master), when it has written its entry. No timer decides the order.
    second_moved = threading.Event()
    real_get_last_hash = first._get_last_hash
    real_execute = second_engine.execute

    def get_last_hash_then_pause():
        # The first writer has read the newest hash; it goes on only once the
        # second writer has reached the lock or written its entry.
        value = real_get_last_hash()
        read_hash.set()
        assert second_moved.wait(timeout=10.0), "the second writer never ran"
        return value

    def execute_and_report(sql, params=()):
        if sql.startswith("BEGIN"):
            second_moved.set()
        return real_execute(sql, params)

    first._get_last_hash = get_last_hash_then_pause  # type: ignore[method-assign]
    second_engine.execute = execute_and_report  # type: ignore[method-assign]

    def second_writer():
        assert read_hash.wait(timeout=10.0)
        second.log(event_type="auth", action="login", user_id="u2")
        second_moved.set()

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


def test_a_failed_rollback_does_not_replace_the_error(tmp_path, monkeypatch, caplog):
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
    with (
        caplog.at_level(logging.ERROR, logger="edb.security.audit"),
        pytest.raises(KeyboardInterrupt),
    ):
        audit.log(event_type="auth", action="login", user_id="u1")
    assert not engine.conn.in_transaction
    # Not raised, but not lost either: the rollback's failure is logged.
    assert "Could not roll back a failed audit write: disk I/O error" in caplog.text


@pytest.mark.parametrize("in_callers_transaction", [False, True])
def test_every_field_is_stored_where_it_belongs(tmp_path, in_callers_transaction):
    # The fields reach the entry by name, on both paths: user_id and username
    # have the same type, so swapped they would misattribute it without an error.
    path = str(tmp_path / "audit.db")
    engine = StorageEngine(path)
    audit = AuditLogger(engine)
    if in_callers_transaction:
        engine.execute("BEGIN")
    audit.log(
        event_type="auth",
        action="login",
        user_id="u-1",
        username="alice",
        details={"k": "v"},
        ip_address="10.0.0.1",
    )
    if in_callers_transaction:
        engine.execute("COMMIT")
    # Read from another connection: the entry must be committed, not only
    # visible to the connection that wrote it.
    entries = AuditLogger(StorageEngine(path)).get_logs()
    assert len(entries) == 1
    entry = entries[0]
    assert (entry["event_type"], entry["action"]) == ("auth", "login")
    assert (entry["user_id"], entry["username"]) == ("u-1", "alice")
    assert entry["ip_address"] == "10.0.0.1"
    assert "v" in str(entry["details"])
