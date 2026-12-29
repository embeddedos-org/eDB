# SPDX-License-Identifier: MIT
"""StorageEngine.backup() returns inside an open write transaction.

backup() read through the calling thread's connection. While that connection
was in a write transaction (Database.transaction()), SQLite answered every
backup step with SQLITE_LOCKED and Connection.backup() retried it without
end, so the call never returned. It now reads through a connection of its
own, which copies the committed state.

The work runs in a daemon thread joined with a timeout, so a regression fails
the test instead of hanging the suite. The transaction and the backup must
run in the same thread: each thread has its own connection.
"""

import os
import sqlite3
import tempfile
import threading

from edb.core.database import Database

TIMEOUT = 20.0


def _run_with_timeout(work) -> dict:
    outcome: dict = {}

    def target() -> None:
        try:
            outcome["result"] = work()
        except BaseException as e:  # reported to the test thread
            outcome["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(TIMEOUT)
    assert not t.is_alive(), "backup() did not return inside a write transaction"
    if "error" in outcome:
        raise outcome["error"]
    return outcome


def _keys(path: str) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return sorted(r[0] for r in conn.execute("SELECT key FROM _kv"))
    finally:
        conn.close()


def test_backup_inside_a_write_transaction_copies_the_committed_state(tmp_db_path: str) -> None:
    dest = os.path.join(tempfile.mkdtemp(), "backup.db")

    def work() -> None:
        db = Database(tmp_db_path)
        try:
            db.kv.set("committed", 1)
            with db.transaction():
                db.kv.set("uncommitted", 2)
                db.engine.backup(dest)
            # The transaction itself is unaffected and commits.
            assert db.kv.get("uncommitted") == 2
        finally:
            db.close()

    _run_with_timeout(work)
    assert _keys(dest) == ["committed"]


def test_backup_outside_a_transaction_copies_everything(tmp_db_path: str) -> None:
    dest = os.path.join(tempfile.mkdtemp(), "backup.db")

    def work() -> None:
        db = Database(tmp_db_path)
        try:
            db.kv.set("a", 1)
            db.kv.set("b", 2)
            db.engine.backup(dest)
        finally:
            db.close()

    _run_with_timeout(work)
    assert _keys(dest) == ["a", "b"]
