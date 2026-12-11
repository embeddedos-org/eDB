"""transaction() does not commit what a failed rollback left on a kept connection (eDB#394).

A rollback that fails leaves the connection in its transaction, so the engine
discards it: closing it undoes the work, and transaction() refuses to commit on
a replaced connection. The last connection to a ":memory:" database is kept
instead, as closing it would free the database, so transaction() saw the same
connection and committed the work the rollback should have undone.
"""

import sqlite3
import threading

import pytest

from edb.core import engine as engine_module
from edb.core.database import Database


@pytest.fixture(params=[":memory:", "file"])
def db(request, tmp_path):
    path = ":memory:" if request.param == ":memory:" else str(tmp_path / "t.db")
    database = Database(path)
    yield database
    database.close()


@pytest.fixture
def mem_db():
    database = Database(":memory:")
    yield database
    database.close()


class _Failures:
    """Makes ROLLBACK, ROLLBACK TO SAVEPOINT and chosen INSERTs fail while on."""

    def __init__(self, monkeypatch):
        self.rollbacks = False
        self.insert_number: int | None = None
        self._inserts = 0
        execute = engine_module._Connection.execute
        rollback = engine_module._Connection.rollback
        failures = self

        def failing_execute(conn, sql, *args):
            if failures.insert_number is not None and sql.lstrip().startswith("INSERT"):
                failures._inserts += 1
                if failures._inserts == failures.insert_number:
                    raise sqlite3.OperationalError("simulated: the insert failed")
            if failures.rollbacks and sql.startswith("ROLLBACK TO SAVEPOINT"):
                raise sqlite3.OperationalError("simulated: ROLLBACK TO failed")
            return execute(conn, sql, *args)

        def failing_rollback(conn):
            if failures.rollbacks:
                raise sqlite3.OperationalError("simulated: ROLLBACK failed")
            return rollback(conn)

        monkeypatch.setattr(engine_module._Connection, "execute", failing_execute)
        monkeypatch.setattr(engine_module._Connection, "rollback", failing_rollback)

    def off(self):
        self.rollbacks = False
        self.insert_number = None


@pytest.fixture
def failures(monkeypatch):
    return _Failures(monkeypatch)


def _fail_a_rollback(db, failures):
    """A rollback inside the block that fails, its error caught by the caller."""
    failures.rollbacks = True
    with pytest.raises(sqlite3.OperationalError, match="simulated"):
        db.engine.rollback()
    failures.off()


def test_a_batch_whose_undo_failed_is_not_committed(db, failures):
    # The issue's case: the batch's second INSERT fails, and both ways of
    # undoing its first fail too. The caller catches the batch's error and
    # the block ends normally.
    with pytest.raises(sqlite3.OperationalError) as caught, db.transaction():
        db.docs.insert("c", {"keep": 1})
        failures.insert_number = 2
        failures.rollbacks = True
        with pytest.raises(sqlite3.OperationalError, match="simulated"):
            db.docs.insert_many("c", [{"a": 1}, {"a": 2}])
        failures.off()
    expected = "kept" if db.engine._uri is not None else "discarded"
    assert expected in str(caught.value)
    # On master the ":memory:" one kept both {"keep": 1} and the batch's {"a": 1}.
    assert db.docs.find("c") == []


def test_the_memory_connection_is_kept_and_refused(mem_db, failures):
    conn = mem_db.engine.conn
    with pytest.raises(sqlite3.OperationalError, match="kept"), mem_db.transaction():
        mem_db.kv.set("k", 1)
        _fail_a_rollback(mem_db, failures)
        assert mem_db.engine.current_conn is conn
        assert mem_db.engine.kept_after_failed_rollback(conn)
    assert mem_db.kv.get("k") is None
    # The refusal rolled the transaction back, which ends the mark.
    assert not conn.in_transaction
    assert not mem_db.engine.kept_after_failed_rollback(conn)


def test_an_inner_block_is_refused_and_the_outer_one_rolls_back(mem_db, failures):
    with pytest.raises(sqlite3.OperationalError, match="kept"), mem_db.transaction():
        mem_db.kv.set("outer", 1)
        with mem_db.transaction():
            mem_db.kv.set("inner", 1)
            _fail_a_rollback(mem_db, failures)
    assert mem_db.kv.get("outer") is None
    assert mem_db.kv.get("inner") is None


def test_an_outer_block_that_catches_the_inner_refusal_is_refused_too(mem_db, failures):
    # Catching the inner block's error does not let the outer one commit what
    # the failed rollback left, nor its own earlier work.
    with pytest.raises(sqlite3.OperationalError, match="kept"), mem_db.transaction():
        mem_db.kv.set("outer", 1)
        with pytest.raises(sqlite3.OperationalError, match="kept"), mem_db.transaction():
            mem_db.kv.set("inner", 1)
            _fail_a_rollback(mem_db, failures)
    assert mem_db.kv.get("outer") is None
    assert mem_db.kv.get("inner") is None


def test_an_error_from_the_block_is_raised_unchanged(mem_db, failures):
    with pytest.raises(RuntimeError, match="the block's own"), mem_db.transaction():
        mem_db.kv.set("k", 1)
        _fail_a_rollback(mem_db, failures)
        raise RuntimeError("the block's own error")
    assert mem_db.kv.get("k") is None


def test_the_next_transaction_commits_as_usual(mem_db, failures):
    with pytest.raises(sqlite3.OperationalError, match="kept"), mem_db.transaction():
        mem_db.kv.set("lost", 1)
        _fail_a_rollback(mem_db, failures)
    with mem_db.transaction():
        mem_db.kv.set("saved", 1)
    assert mem_db.kv.get("saved") == 1
    assert mem_db.kv.get("lost") is None


def test_if_the_rollback_of_the_block_fails_too_nothing_is_committed(mem_db, failures):
    conn = mem_db.engine.conn
    with (
        pytest.raises(sqlite3.OperationalError, match="simulated") as caught,
        mem_db.transaction(),
    ):
        mem_db.kv.set("k", 1)
        _fail_a_rollback(mem_db, failures)
        failures.rollbacks = True  # the refusal's own rollback fails as well
    # That failure is raised, as on a file database, with the refusal attached.
    assert "kept" in str(caught.value.__context__)
    # Still in the transaction: nothing was committed, and it is still marked.
    assert conn.in_transaction
    assert mem_db.engine.kept_after_failed_rollback(conn)
    failures.off()
    conn.rollback()
    # Its transaction has ended, so the mark no longer counts, even before the
    # next use of the connection clears it.
    assert not mem_db.engine.kept_after_failed_rollback(conn)
    assert mem_db.kv.get("k") is None


def test_a_connection_kept_outside_a_transaction_is_not_marked(mem_db):
    conn = mem_db.engine.conn
    mem_db.engine.discard_connection()  # kept, with nothing pending
    assert mem_db.engine.current_conn is conn
    assert not mem_db.engine.kept_after_failed_rollback(conn)
    with mem_db.transaction():
        mem_db.kv.set("k", 1)
    assert mem_db.kv.get("k") == 1


def test_a_file_connection_is_discarded_not_marked(tmp_path, failures):
    db = Database(str(tmp_path / "t.db"))
    conn = db.engine.conn
    with pytest.raises(sqlite3.OperationalError, match="discarded"), db.transaction():
        db.kv.set("k", 1)
        _fail_a_rollback(db, failures)
    assert db.engine.current_conn is not conn
    assert not db.engine.kept_after_failed_rollback(conn)
    assert db.kv.get("k") is None
    db.close()


def test_close_forgets_the_mark(failures):
    db = Database(":memory:")
    db.engine.execute("BEGIN")
    _fail_a_rollback(db, failures)
    conn = db.engine.current_conn
    assert db.engine.kept_after_failed_rollback(conn)
    db.close()
    # Asking about the closed connection says no rather than raising.
    assert not db.engine.kept_after_failed_rollback(conn)


def test_a_kept_connection_closed_later_is_no_longer_kept(mem_db):
    # The kept connection is closed by a later discard once another thread has
    # a connection of its own; asking about it then says no rather than raising.
    engine = mem_db.engine
    kept = engine.conn
    engine.execute("BEGIN")
    engine.discard_connection()
    assert engine.kept_after_failed_rollback(kept)
    other = threading.Thread(target=lambda: engine.conn)
    other.start()
    other.join()
    engine.discard_connection()
    assert engine.conn is not kept
    assert engine.kept_after_failed_rollback(kept) is False
    assert not engine._has_kept


@pytest.mark.parametrize("how", ["transaction ends", "close"])
def test_the_hot_path_flag_goes_back_down(mem_db, how):
    # _get_conn() checks a flag before the set; once no connection is kept, the
    # flag is down again, so every later statement skips the set.
    engine = mem_db.engine
    engine.execute("BEGIN")
    engine.discard_connection()
    assert engine._has_kept
    if how == "close":
        engine.close()
    else:
        engine.conn.rollback()
        engine.conn  # noqa: B018 - _get_conn() clears the mark
    assert not engine._has_kept
