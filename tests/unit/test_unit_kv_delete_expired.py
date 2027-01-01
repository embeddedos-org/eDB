# SPDX-License-Identifier: MIT
"""KeyValueStore.delete() reports an expired key as not found.

get(), exists(), get_many(), list_keys() and count() all treat an expired key
as absent, but delete() returned True for one, so DELETE /kv/{key} answered
200 and wrote a kv_delete audit entry for a key GET /kv/{key} answered 404
for. The expired row is still removed.
"""

import sqlite3

from edb.core.database import Database


def _expire(db: Database, key: str) -> None:
    """Make ``key`` expired without sleeping: move its expiry into the past."""
    db.engine.execute("UPDATE _kv SET expires_at = 1 WHERE key = ?", (key,))
    db.engine.commit()


def _rows(path: str, key: str) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM _kv WHERE key = ?", (key,)).fetchone()[0])
    finally:
        conn.close()


def test_deleting_an_expired_key_reports_false_and_removes_the_row(
    db: Database, tmp_db_path: str
) -> None:
    db.kv.set("session", "abc", ttl=60)
    _expire(db, "session")
    assert db.kv.exists("session") is False
    assert db.kv.delete("session") is False
    assert _rows(tmp_db_path, "session") == 0


def test_deleting_a_live_key_reports_true(db: Database, tmp_db_path: str) -> None:
    db.kv.set("live", 1, ttl=60)
    db.kv.set("forever", 2)
    assert db.kv.delete("live") is True
    assert db.kv.delete("forever") is True
    assert _rows(tmp_db_path, "live") == 0
    assert _rows(tmp_db_path, "forever") == 0


def test_deleting_a_missing_key_reports_false(db: Database) -> None:
    assert db.kv.delete("never-set") is False
    db.kv.set("once", 1)
    assert db.kv.delete("once") is True
    assert db.kv.delete("once") is False


def test_delete_inside_a_transaction(db: Database) -> None:
    db.kv.set("live", 1)
    db.kv.set("old", 2, ttl=60)
    _expire(db, "old")
    with db.transaction():
        assert db.kv.delete("live") is True
        assert db.kv.delete("old") is False
    assert db.kv.get("live") is None
