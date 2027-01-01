# SPDX-License-Identifier: MIT
"""An interrupt just after BEGIN in DocumentStore.update() is rolled back.

BEGIN IMMEDIATE ran before the try whose handler rolls back, so a
KeyboardInterrupt landing between the two left the connection inside the
transaction: commit() does nothing there, and every later write on that
connection looked saved and was never committed (eDB#267). The other writers
moved their BEGIN inside the try in eDB#359; this one had been missed.
"""

import sqlite3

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


def _interrupt_just_after_begin(monkeypatch):
    """Raise KeyboardInterrupt right after the first BEGIN IMMEDIATE has run."""
    real_execute = StorageEngine.execute
    fired: list[str] = []

    def execute(engine, sql, params=()):
        cur = real_execute(engine, sql, params)
        if sql == "BEGIN IMMEDIATE" and not fired:
            fired.append(sql)
            raise KeyboardInterrupt
        return cur

    monkeypatch.setattr(StorageEngine, "execute", execute)
    return fired


def test_an_interrupt_just_after_begin_is_undone(db, path, monkeypatch):
    db.docs.insert("c", {"n": 1}, doc_id="d")
    fired = _interrupt_just_after_begin(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        db.docs.update("c", "d", {"n": 2})
    monkeypatch.undo()
    assert fired
    assert not db.engine.conn.in_transaction
    db.kv.set("after", 3)
    assert _keys_seen_elsewhere(path) == ["after"]


def test_the_write_still_works_without_an_interrupt(db, path):
    db.docs.insert("c", {"n": 1}, doc_id="d")
    db.docs.update("c", "d", {"n": 2})
    doc = db.docs.find_by_id("c", "d")
    assert doc is not None
    assert doc.data == {"n": 2}
