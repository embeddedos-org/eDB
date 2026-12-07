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


def _interrupt_on(monkeypatch, sql_prefix, after=0):
    """Make the engine raise KeyboardInterrupt on a statement starting with
    ``sql_prefix``, after letting ``after`` of them through."""
    real_execute = StorageEngine.execute
    seen = {"n": 0}

    def execute(engine, sql, params=()):
        if sql.startswith(sql_prefix):
            seen["n"] += 1
            if seen["n"] > after:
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
    db.kv.set("expired", 2, ttl=0.001)
    time.sleep(0.01)
    _interrupt_on(monkeypatch, "DELETE FROM _kv WHERE key IN")
    with pytest.raises(KeyboardInterrupt):
        db.kv.get_many(["live", "expired"])
    monkeypatch.undo()
    assert not db.engine.conn.in_transaction
    db.kv.set("after", 3)
    assert "after" in _keys_seen_elsewhere(path)
