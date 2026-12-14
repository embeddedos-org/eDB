"""commit() logs a transaction eDB did not open, and stays quiet for its own (eDB#267).

A commit() inside a transaction is skipped, which is right when eDB opened the
transaction (the owner commits it) and silently loses the write when no owner
exists, as after a failed ROLLBACK. The engine marks eDB's own transactions with
owning(); commit() logs only when no mark is set.
"""

import logging
import threading

import pytest

from edb.core.database import Database
from edb.core.engine import StorageEngine

LOGGER = "edb.core.engine"


@pytest.fixture
def mem():
    engine = StorageEngine(":memory:")
    engine.execute("CREATE TABLE t (v INTEGER)")
    yield engine
    engine.close()


def _skipped(caplog):
    return [r for r in caplog.records if r.name == LOGGER and "commit() skipped" in r.getMessage()]


def test_commit_inside_a_transaction_edb_did_not_open_is_logged(mem, caplog):
    mem.execute("BEGIN")
    mem.execute("INSERT INTO t VALUES (1)")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        mem.commit()
    assert len(_skipped(caplog)) == 1
    assert mem.conn.in_transaction  # still skipped, as before
    mem.rollback()


def test_a_kv_write_in_a_callers_transaction_is_logged_and_not_saved(caplog):
    db = Database(":memory:")
    try:
        db.engine.execute("BEGIN")
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            db.kv.set("k", "v")
        assert len(_skipped(caplog)) == 1
        assert db.engine.conn.in_transaction
        db.engine.rollback()
        assert db.kv.get("k") is None
    finally:
        db.close()


def test_a_database_transaction_is_not_logged(caplog):
    db = Database(":memory:")
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER), db.transaction():
            db.kv.set("a", 1)
            db.docs.insert("items", {"n": 1})
            db.engine.commit()
        assert _skipped(caplog) == []
        assert db.kv.get("a") == 1
    finally:
        db.close()


def test_insert_many_inside_its_own_transaction_is_not_logged(caplog):
    db = Database(":memory:")
    try:
        db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, n INT)")
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            db.sql.insert_many("items", [{"id": 1, "n": 1}, {"id": 2, "n": 2}])
            db.docs.insert_many("notes", [{"x": 1}, {"x": 2}])
            db.graph.delete_node("missing")
        assert _skipped(caplog) == []
    finally:
        db.close()


def test_owning_is_per_thread(mem, caplog):
    # The mark is set on this thread only: another thread's unowned transaction
    # is still logged while this thread is inside owning().
    errors = []

    def other_thread():
        try:
            mem.execute("BEGIN")
            mem.execute("INSERT INTO t VALUES (2)")
            mem.commit()
            mem.rollback()
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    with caplog.at_level(logging.WARNING, logger=LOGGER), mem.owning():
        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
    assert errors == []
    assert len(_skipped(caplog)) == 1
