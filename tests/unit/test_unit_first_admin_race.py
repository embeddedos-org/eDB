"""ensure_admin_exists() creates one first admin, however many processes call it (eDB#401).

It checked for an active admin, then inserted one, with no lock between the
two steps, so processes calling it at once with different usernames (two
`edb admin create` runs, or API workers starting with EDB_CREATE_ADMIN) each
saw no admin and each created one. Two managers on two engines here stand in
for two processes.
"""

import logging
import sqlite3
import threading

import pytest

from edb.auth.models import Role
from edb.auth.users import UserManager
from edb.core.engine import StorageEngine

PASSWORD = "Start-Admin-Pw1"


def _admins(engine):
    rows = engine.fetchall(
        "SELECT username FROM _edb_users WHERE role = ? AND is_active = 1",
        (Role.ADMIN.value,),
    )
    return sorted(row["username"] for row in rows)


def test_a_caller_that_found_no_admin_is_not_overtaken(tmp_path):
    path = str(tmp_path / "users.db")
    first = UserManager(StorageEngine(path))
    second_engine = StorageEngine(path)
    second = UserManager(second_engine)
    checked = threading.Event()
    # Set when the second caller reaches the write lock, or, without the lock
    # (master), when it has created its admin. No timer decides the order.
    second_moved = threading.Event()
    real_create_user = first.create_user
    real_execute = second_engine.execute

    def create_user_after_a_pause(*args, **kwargs):
        # The first caller has found no admin; it goes on only once the second
        # caller has reached the lock or created its own admin.
        checked.set()
        assert second_moved.wait(timeout=10.0), "the second caller never ran"
        return real_create_user(*args, **kwargs)

    def execute_and_report(sql, params=()):
        if sql.startswith("BEGIN"):
            second_moved.set()
        return real_execute(sql, params)

    first.create_user = create_user_after_a_pause  # type: ignore[method-assign]
    second_engine.execute = execute_and_report  # type: ignore[method-assign]
    results = {}

    def second_caller():
        assert checked.wait(timeout=10.0)
        results["second"] = second.ensure_admin_exists("admin2", PASSWORD)
        second_moved.set()

    thread = threading.Thread(target=second_caller)
    thread.start()
    results["first"] = first.ensure_admin_exists("admin1", PASSWORD)
    thread.join(timeout=10.0)

    assert not thread.is_alive()
    # The second caller waited for the first's admin and created none.
    assert results == {"first": True, "second": False}
    assert _admins(StorageEngine(path)) == ["admin1"]


def test_many_callers_on_separate_connections_create_one_admin(tmp_path):
    path = str(tmp_path / "users.db")
    UserManager(StorageEngine(path))
    start = threading.Barrier(4)
    created = []
    errors = []

    def caller(n):
        manager = UserManager(StorageEngine(path))
        start.wait()
        try:
            created.append(manager.ensure_admin_exists(f"admin{n}", PASSWORD))
        except Exception as e:  # reported below, rather than as a short count
            errors.append(e)

    threads = [threading.Thread(target=caller, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60.0)

    assert errors == []
    assert sorted(created) == [False, False, False, True]
    assert len(_admins(StorageEngine(path))) == 1


def test_an_existing_admin_takes_no_write_lock(tmp_path):
    path = str(tmp_path / "users.db")
    manager = UserManager(StorageEngine(path))
    manager.ensure_admin_exists("admin1", PASSWORD)
    # Another connection holds the write lock; the check still answers at once.
    other = StorageEngine(path)
    other.execute("BEGIN IMMEDIATE")
    try:
        assert manager.ensure_admin_exists("admin2", PASSWORD) is False
    finally:
        other.execute("ROLLBACK")
    assert _admins(StorageEngine(path)) == ["admin1"]


def test_an_admin_in_a_callers_transaction_is_committed_by_the_caller(tmp_path):
    engine = StorageEngine(str(tmp_path / "users.db"))
    manager = UserManager(engine)
    engine.execute("BEGIN")
    assert manager.ensure_admin_exists("admin1", PASSWORD) is True
    # Still the caller's transaction: the method neither committed nor ended it.
    assert engine.conn.in_transaction
    engine.execute("ROLLBACK")
    assert _admins(engine) == []
    engine.execute("BEGIN")
    assert manager.ensure_admin_exists("admin1", PASSWORD) is True
    engine.execute("COMMIT")
    assert _admins(engine) == ["admin1"]


def test_a_failed_creation_leaves_no_transaction_open(tmp_path, monkeypatch):
    engine = StorageEngine(str(tmp_path / "users.db"))
    manager = UserManager(engine)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(manager, "create_user", interrupted)
    with pytest.raises(KeyboardInterrupt):
        manager.ensure_admin_exists("admin1", PASSWORD)
    assert not engine.conn.in_transaction
    monkeypatch.undo()
    assert manager.ensure_admin_exists("admin1", PASSWORD) is True
    assert _admins(engine) == ["admin1"]


def test_a_failed_rollback_does_not_replace_the_error(tmp_path, monkeypatch, caplog):
    engine = StorageEngine(str(tmp_path / "users.db"))
    manager = UserManager(engine)
    real_rollback = engine.rollback

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    def rollback_fails():
        real_rollback()
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(manager, "create_user", interrupted)
    monkeypatch.setattr(engine, "rollback", rollback_fails)
    with (
        caplog.at_level(logging.ERROR, logger="edb.auth.users"),
        pytest.raises(KeyboardInterrupt),
    ):
        manager.ensure_admin_exists("admin1", PASSWORD)
    assert not engine.conn.in_transaction
    # Not raised, but not lost either: the rollback's failure is logged.
    assert "Could not roll back a failed admin creation: disk I/O error" in caplog.text
