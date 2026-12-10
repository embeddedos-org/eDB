"""Unit tests for the Database facade (src/edb/core/database.py).

Covers the previously untested surface: the context-manager protocol,
the engine property, close(), the savepoint transaction (commit and
rollback paths), and __repr__. Part of the eDB#88 coverage drive.
"""

import sqlite3

import pytest

from edb.core.database import Database


@pytest.fixture
def mem_db():
    db = Database(":memory:")
    yield db
    db.close()


def test_context_manager_returns_self_and_closes():
    with Database(":memory:") as db:
        assert isinstance(db, Database)
        assert db.kv is not None
    # __exit__ closed the engine: the in-memory DB is gone, so the lazy
    # reopen yields an empty database with no _kv table.
    with pytest.raises(sqlite3.OperationalError):
        db.kv.set("k", "v")


def test_engine_property_exposes_storage_engine():
    with Database(":memory:") as db:
        assert db.engine is db._engine


def test_repr_mentions_path():
    with Database(":memory:") as db:
        assert repr(db) == "Database(path=':memory:')"


def test_close_is_idempotent_enough_to_call_twice(mem_db):
    mem_db.close()
    mem_db.close()  # must not raise


def test_transaction_commits(mem_db):
    with mem_db.transaction():
        mem_db.kv.set("committed", "yes")
    assert mem_db.kv.get("committed") == "yes"


def test_transaction_rolls_back_on_exception(mem_db):
    with pytest.raises(RuntimeError, match="boom"), mem_db.transaction():
        mem_db.kv.set("rolled-back", "no")
        raise RuntimeError("boom")
    assert mem_db.kv.get("rolled-back") is None


def test_transaction_exception_propagates(mem_db):
    with pytest.raises(ValueError), mem_db.transaction():
        raise ValueError("propagates")


def test_subsystems_share_the_engine(mem_db):
    assert mem_db.kv._e is mem_db.engine
    assert mem_db.sql._e is mem_db.engine
    assert mem_db.docs._e is mem_db.engine
    assert mem_db.graph._e is mem_db.engine
    assert mem_db.fts._e is mem_db.engine


# --- a transaction rolled back inside the block (eDB#393) --------------------


@pytest.fixture(params=["file", "memory"])
def any_db(request, tmp_path):
    db = Database(str(tmp_path / "t.db") if request.param == "file" else ":memory:")
    yield db
    db.close()


def test_an_error_after_a_rollback_inside_the_block_is_not_replaced(any_db):
    # The block's error used to be replaced by "no such savepoint" when
    # transaction() tried to undo a savepoint the rollback had already removed.
    with pytest.raises(ValueError, match="the block's own error"), any_db.transaction():
        any_db.kv.set("k", "v")
        any_db.engine.rollback()
        raise ValueError("the block's own error")
    assert any_db.kv.get("k") is None
    assert not any_db.engine.conn.in_transaction


def test_a_block_that_ends_after_a_rollback_inside_it_says_so(any_db):
    # It raised "no such savepoint". The write before the rollback is gone, and
    # the one after it was made outside any transaction, so it was saved.
    with (
        pytest.raises(sqlite3.OperationalError, match="rolled back inside the block"),
        any_db.transaction(),
    ):
        any_db.kv.set("before", 1)
        any_db.engine.rollback()
        any_db.kv.set("after", 2)
    assert any_db.kv.get("before") is None
    assert any_db.kv.get("after") == 2
    assert not any_db.engine.conn.in_transaction


@pytest.mark.parametrize("store", ["sql", "docs"])
def test_a_batch_whose_undo_fails_reaches_the_caller_with_its_own_error(any_db, monkeypatch, store):
    # insert_many() cannot undo its batch, so it rolls back the caller's whole
    # transaction; the caller, which does not catch the batch's error, must
    # still get that error rather than transaction()'s "no such savepoint".
    from edb.core.engine import StorageEngine
    from edb.core.models import ColumnDefinition, ColumnType, TableSchema

    any_db.sql.create_table(
        TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
    )
    any_db.sql.insert("t", {"id": 3})
    real_execute = StorageEngine.execute
    seen = {"documents": 0, "undo": 0}

    def execute(engine, sql, params=()):
        if sql.startswith("INSERT INTO _documents"):
            seen["documents"] += 1
            if seen["documents"] == 2:
                raise sqlite3.OperationalError("the batch's own error")
        if sql.startswith(("ROLLBACK TO SAVEPOINT insert_many_", "ROLLBACK TO SAVEPOINT doc_")):
            seen["undo"] += 1
            raise sqlite3.OperationalError("simulated: cannot undo the batch")
        return real_execute(engine, sql, params)

    expected: type[sqlite3.Error]
    if store == "sql":
        expected, match = sqlite3.IntegrityError, "UNIQUE"
    else:
        expected, match = sqlite3.OperationalError, "the batch's own error"
    with pytest.raises(expected, match=match), any_db.transaction():
        monkeypatch.setattr(StorageEngine, "execute", execute)
        if store == "sql":
            any_db.sql.insert_many("t", [{"id": 1}, {"id": 3}])
        else:
            any_db.docs.insert_many("c", [{"a": 1}, {"b": 2}])
    monkeypatch.undo()
    assert seen["undo"] == 1, "the batch's undo was never attempted"
    assert [r["id"] for r in any_db.sql.select("t").rows] == [3]
    assert any_db.docs.find("c") == []
