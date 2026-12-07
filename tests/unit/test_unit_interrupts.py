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
