"""An interrupt must not leave a connection inside its transaction (eDB#359).

Database.transaction(), KeyValueStore.set_many() and KeyValueStore.get_many()
rolled back only on Exception. A KeyboardInterrupt (or SystemExit) is not one,
so it skipped the rollback and left the savepoint open: every later write on
that connection looked saved and was never committed (eDB#267). Each test
interrupts the work, then checks that the connection is out of its transaction
and that a later write reaches another connection.
"""

import sqlite3
import time

import pytest

from edb.core.database import Database
from edb.core.engine import StorageEngine


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "i.db")


@pytest.fixture
def db(path):
    database = Database(path)
    yield database
    database.close()


def _keys_seen_elsewhere(path):
    """The keys another connection to the same file sees, i.e. committed ones."""
    other = sqlite3.connect(path)
    try:
        return sorted(row[0] for row in other.execute("SELECT key FROM _kv"))
    finally:
        other.close()


def _interrupt_on(monkeypatch, sql_prefix, after=0, once=False):
    """Make the engine raise KeyboardInterrupt on a statement starting with
    ``sql_prefix``, after letting ``after`` of them through; with ``once``,
    only on the first such statement after those."""
    real_execute = StorageEngine.execute
    seen = {"n": 0}

    def execute(engine, sql, params=()):
        if sql.startswith(sql_prefix):
            seen["n"] += 1
            if seen["n"] > after and not (once and seen["n"] > after + 1):
                raise KeyboardInterrupt
        return real_execute(engine, sql, params)

    monkeypatch.setattr(StorageEngine, "execute", execute)


def test_an_interrupt_inside_transaction_rolls_the_block_back(db, path):
    db.kv.set("before", 1)
    with pytest.raises(KeyboardInterrupt), db.transaction():
        db.kv.set("inside", 2)
        raise KeyboardInterrupt
    assert not db.engine.conn.in_transaction
    assert db.kv.get("inside") is None
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after", "before"]


def test_an_interrupt_in_set_many_undoes_the_batch(db, path, monkeypatch):
    _interrupt_on(monkeypatch, "INSERT OR REPLACE INTO _kv", after=1)
    with pytest.raises(KeyboardInterrupt):
        db.kv.set_many({"a": 1, "b": 2, "c": 3})
    monkeypatch.undo()
    assert not db.engine.conn.in_transaction
    assert db.kv.get("a") is None
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after"]


def test_an_interrupt_in_get_many_cleanup_is_raised_and_undone(db, path, monkeypatch):
    db.kv.set("live", 1)
    db.kv.set("expired", 2, ttl=10)
    # Read 60 s later instead of sleeping, so "expired" is expired whatever
    # the clock or the scheduler does.
    later = time.time() + 60
    monkeypatch.setattr("edb.core.keyvalue.time.time", lambda: later)
    # Interrupt once the cleanup DELETE has run, on the RELEASE that would
    # commit it, so the rollback has a deleted row to restore.
    _interrupt_on(monkeypatch, "RELEASE SAVEPOINT", once=True)
    with pytest.raises(KeyboardInterrupt):
        db.kv.get_many(["live", "expired"])
    monkeypatch.undo()
    assert not db.engine.conn.in_transaction
    # Rolled back, not released: the deleted row is back.
    assert db.engine.execute("SELECT key FROM _kv WHERE key = 'expired'").fetchone() is not None
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after", "expired", "live"]


# ── An interrupt just after the savepoint opens (srpatcha, review of #361) ──
# Each SAVEPOINT used to run on the line before its try, so an interrupt that
# landed right after it skipped the handler and left the savepoint open. Here
# the statement really runs, then the interrupt arrives.


def _interrupt_after(monkeypatch, sql_prefix):
    """Run the first statement starting with ``sql_prefix``, then raise
    KeyboardInterrupt, as a signal arriving just after it would."""
    real_execute = StorageEngine.execute
    fired: list[str] = []

    def execute(engine, sql, params=()):
        result = real_execute(engine, sql, params)
        if sql.startswith(sql_prefix) and not fired:
            fired.append(sql)
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(StorageEngine, "execute", execute)
    return fired


def test_an_interrupt_just_after_set_manys_savepoint_is_undone(db, path, monkeypatch):
    fired = _interrupt_after(monkeypatch, "SAVEPOINT")
    with pytest.raises(KeyboardInterrupt):
        db.kv.set_many({"a": 1, "b": 2})
    monkeypatch.undo()
    assert fired
    assert not db.engine.conn.in_transaction
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after"]


def test_an_interrupt_just_after_get_manys_savepoint_is_undone(db, path, monkeypatch):
    db.kv.set("live", 1)
    db.kv.set("expired", 2, ttl=10)
    later = time.time() + 60
    monkeypatch.setattr("edb.core.keyvalue.time.time", lambda: later)
    fired = _interrupt_after(monkeypatch, "SAVEPOINT")
    with pytest.raises(KeyboardInterrupt):
        db.kv.get_many(["live", "expired"])
    monkeypatch.undo()
    assert fired
    assert not db.engine.conn.in_transaction
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after", "expired", "live"]


class _InterruptAfterSavepoint:
    """A connection whose SAVEPOINT runs and is then interrupted.

    transaction() calls the sqlite3 connection directly, so the engine's
    execute() cannot be patched there; this stands in for that connection.
    """

    def __init__(self, real):
        self._real = real

    def execute(self, sql, *args):
        result = self._real.execute(sql, *args)
        if sql.startswith("SAVEPOINT sp_"):
            raise KeyboardInterrupt
        return result

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_an_interrupt_just_after_transactions_savepoint_is_undone(db, path, monkeypatch):
    db.kv.set("before", 1)
    real = db.engine.conn
    wrapper = _InterruptAfterSavepoint(real)
    monkeypatch.setattr(StorageEngine, "conn", property(lambda self: wrapper))
    monkeypatch.setattr(StorageEngine, "current_conn", property(lambda self: wrapper))
    with pytest.raises(KeyboardInterrupt), db.transaction():
        pytest.fail("the block must not run")
    monkeypatch.undo()
    assert not real.in_transaction
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after", "before"]


def test_a_failed_savepoint_in_set_many_leaves_the_callers_transaction(db, path, monkeypatch):
    # SAVEPOINT itself fails, so nothing was opened: the batch must not roll
    # back past it into the caller's transaction, which still commits.
    real_execute = StorageEngine.execute

    def execute(engine, sql, params=()):
        if sql.startswith("SAVEPOINT _kv_batch"):
            raise sqlite3.OperationalError("out of memory")
        return real_execute(engine, sql, params)

    with db.transaction():
        db.kv.set("kept", 1)
        monkeypatch.setattr(StorageEngine, "execute", execute)
        with pytest.raises(sqlite3.OperationalError, match="out of memory"):
            db.kv.set_many({"a": 1})
        monkeypatch.undo()
        db.kv.set("also_kept", 2)
    assert _keys_seen_elsewhere(path) == ["also_kept", "kept"]


class _FailingSavepoint(_InterruptAfterSavepoint):
    """A connection whose SAVEPOINT fails without opening anything."""

    def execute(self, sql, *args):
        if sql.startswith("SAVEPOINT sp_"):
            raise sqlite3.OperationalError("out of memory")
        return self._real.execute(sql, *args)


def test_a_failed_savepoint_in_transaction_is_raised_and_nothing_undone(db, path, monkeypatch):
    db.kv.set("before", 1)
    real = db.engine.conn
    wrapper = _FailingSavepoint(real)
    monkeypatch.setattr(StorageEngine, "conn", property(lambda self: wrapper))
    monkeypatch.setattr(StorageEngine, "current_conn", property(lambda self: wrapper))
    with pytest.raises(sqlite3.OperationalError, match="out of memory"), db.transaction():
        pytest.fail("the block must not run")
    monkeypatch.undo()
    # The connection was kept, not discarded, and still works.
    assert db.engine.conn is real
    assert not real.in_transaction
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after", "before"]


def test_a_failed_savepoint_in_get_many_cleanup_still_returns_the_values(db, monkeypatch):
    db.kv.set("live", 1)
    db.kv.set("expired", 2, ttl=10)
    later = time.time() + 60
    monkeypatch.setattr("edb.core.keyvalue.time.time", lambda: later)
    real_execute = StorageEngine.execute

    def execute(engine, sql, params=()):
        if sql.startswith("SAVEPOINT _kv_batch"):
            raise sqlite3.OperationalError("out of memory")
        return real_execute(engine, sql, params)

    monkeypatch.setattr(StorageEngine, "execute", execute)
    # The cleanup is best effort: the values are returned, and with no
    # savepoint open there is nothing to roll back.
    assert db.kv.get_many(["live", "expired"]) == {"live": 1}
    monkeypatch.undo()
    assert not db.engine.conn.in_transaction
