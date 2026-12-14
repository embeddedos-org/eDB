import logging
import sqlite3
from typing import cast

import pytest

from edb.core.engine import StorageEngine
from edb.core.keyvalue import (
    _BATCH_SAVEPOINT,
    _RELEASE_SAVEPOINT_SQL,
    _ROLLBACK_TO_SAVEPOINT_SQL,
    _SAVEPOINT_SQL,
    KeyValueStore,
    _prefix_upper_bound,
)


@pytest.fixture
def kv_store():
    # Use the actual production engine in memory to mirror transaction behavior accurately
    engine = StorageEngine(":memory:")
    return KeyValueStore(engine)

def test_set_and_get_many(kv_store):
    data = {"k1": "v1", "k2": "v2", "k3": "v3"}

    inserted = kv_store.set_many(data)
    assert len(inserted) == 3
    assert kv_store.count() == 3

    fetched = kv_store.get_many(["k1", "k3", "k99"])
    assert fetched == {"k1": "v1", "k3": "v3"}
    assert "k99" not in fetched

def test_ttl_expiration_and_filtering(kv_store):
    # Set one key that lasts a while and one that is already expired
    kv_store.set("alive", "yes", ttl=10)
    kv_store.set("dead", "no", ttl=-1)

    assert kv_store.count() == 1

    keys = kv_store.list_keys()
    assert "alive" in keys
    assert "dead" not in keys

    # get_many() should not return the dead key and should physically delete it
    fetched = kv_store.get_many(["alive", "dead"])
    assert "alive" in fetched
    assert "dead" not in fetched

    # Assert row was actually deleted from disk
    cur = kv_store._e.execute("SELECT COUNT(*) as c FROM _kv WHERE key = ?", ("dead",))
    assert cur.fetchone()["c"] == 0

def test_prune_expired(kv_store):
    kv_store.set("k1", "v1", ttl=10)
    kv_store.set("k2", "v2", ttl=-1)
    kv_store.set("k3", "v3", ttl=-10)

    cur = kv_store._e.execute("SELECT COUNT(*) as c FROM _kv")
    assert cur.fetchone()["c"] == 3

    deleted_count = kv_store.prune_expired()
    assert deleted_count == 2

    cur = kv_store._e.execute("SELECT COUNT(*) as c FROM _kv")
    assert cur.fetchone()["c"] == 1


def test_get_expired_key_deletes_and_returns_none(kv_store):
    kv_store.set("ghost", "boo", ttl=-1)

    assert kv_store.get("ghost") is None

    # The expired row is physically removed by the get, not just hidden
    cur = kv_store._e.execute("SELECT COUNT(*) as c FROM _kv WHERE key = ?", ("ghost",))
    assert cur.fetchone()["c"] == 0


def test_get_many_empty_keys(kv_store):
    kv_store.set("k1", "v1")
    assert kv_store.get_many([]) == {}


def test_set_many_empty_mapping(kv_store):
    assert kv_store.set_many({}) == []
    assert kv_store.count() == 0


class _FailingEngine:
    """Engine wrapper that delegates to a real engine but raises on
    statements matching a predicate, recording what it was asked to run."""

    def __init__(self, real, fail_pred):
        self._real = real
        self._fail_pred = fail_pred
        self.seen = []

    def execute(self, sql, params=()):
        self.seen.append(sql)
        if self._fail_pred(sql):
            raise RuntimeError("injected failure")
        return self._real.execute(sql, params)

    def commit(self):
        return self._real.commit()

    def owning(self):
        # The store marks its own transactions through the engine (eDB#267).
        return self._real.owning()

    def rollback(self):
        # The store rolls back through the engine (eDB#267); record and fail it
        # like the "ROLLBACK" statement it replaced.
        self.seen.append("ROLLBACK")
        if self._fail_pred("ROLLBACK"):
            raise RuntimeError("injected failure")
        return self._real.rollback()


def test_get_many_delete_failure_rolls_back(kv_store):
    kv_store.set("alive", "yes", ttl=10)
    kv_store.set("dead", "no", ttl=-1)

    failing = _FailingEngine(
        kv_store._e, lambda sql: sql.startswith("DELETE FROM _kv WHERE key IN")
    )
    kv_store._e = failing

    # The expired key is excluded from the result even though its
    # physical deletion failed and the delete transaction rolled back
    fetched = kv_store.get_many(["alive", "dead"])
    assert fetched == {"alive": "yes"}
    assert "ROLLBACK TO SAVEPOINT _kv_batch" in failing.seen
    # And released: rolling back to a savepoint without releasing it leaves
    # the savepoint on the stack and the standalone operation's transaction
    # open, which these tests would otherwise not notice.
    assert "RELEASE SAVEPOINT _kv_batch" in failing.seen


def test_get_many_logs_a_failed_cleanup(kv_store, caplog):
    kv_store.set("dead", "no", ttl=-1)
    kv_store._e = _FailingEngine(
        kv_store._e, lambda sql: sql.startswith("DELETE FROM _kv WHERE key IN")
    )
    with caplog.at_level("WARNING", logger="edb.core.keyvalue"):
        assert kv_store.get_many(["dead"]) == {}
    [record] = [r for r in caplog.records if r.name == "edb.core.keyvalue"]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == "get_many() could not delete 1 expired key(s); rolling back"
    assert "injected failure" in caplog.text


def test_get_many_raises_when_the_rollback_fails_too(kv_store, caplog):
    # A failed ROLLBACK can leave the connection inside the transaction, where
    # later writes would never be committed, so get_many() must not carry on.
    kv_store.set("dead", "no", ttl=-1)
    kv_store._e = _FailingEngine(
        kv_store._e, lambda sql: sql.startswith(("DELETE FROM _kv WHERE key IN", "ROLLBACK"))
    )
    with (
        caplog.at_level("WARNING", logger="edb.core.keyvalue"),
        pytest.raises(RuntimeError, match="injected failure"),
    ):
        kv_store.get_many(["dead"])
    [record] = [r for r in caplog.records if r.name == "edb.core.keyvalue"]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == "get_many() could not delete 1 expired key(s); rolling back"


def test_writes_after_a_failed_cleanup_are_committed(tmp_path):
    path = str(tmp_path / "kv.db")
    engine = StorageEngine(path)
    failing = _FailingEngine(engine, lambda sql: sql.startswith("DELETE FROM _kv WHERE key IN"))
    kv = KeyValueStore(cast(StorageEngine, failing))
    kv.set("dead", "no", ttl=-1)
    assert kv.get_many(["dead"]) == {}
    assert engine.conn.in_transaction is False
    kv.set("after", "kept")
    check = sqlite3.connect(path)
    try:
        assert check.execute("SELECT value FROM _kv WHERE key = 'after'").fetchone() == ('"kept"',)
    finally:
        check.close()


def test_set_many_insert_failure_rolls_back_and_raises(kv_store):
    failing = _FailingEngine(
        kv_store._e, lambda sql: sql.startswith("INSERT OR REPLACE")
    )
    kv_store._e = failing

    with pytest.raises(RuntimeError, match="injected failure"):
        kv_store.set_many({"a": 1})
    assert "ROLLBACK TO SAVEPOINT _kv_batch" in failing.seen
    # And released: rolling back to a savepoint without releasing it leaves
    # the savepoint on the stack and the standalone operation's transaction
    # open, which these tests would otherwise not notice.
    assert "RELEASE SAVEPOINT _kv_batch" in failing.seen


def test_set_many_inside_database_transaction():
    from edb.core.database import Database

    db = Database(":memory:")
    with db.transaction():
        db.kv.set("a", 1)
        db.kv.set_many({"b": 2, "c": 3})
    assert db.kv.get_many(["a", "b", "c"]) == {"a": 1, "b": 2, "c": 3}
    assert not db.engine.conn.in_transaction
    db.close()


def test_set_many_inside_transaction_is_undone_by_outer_rollback():
    from edb.core.database import Database

    db = Database(":memory:")
    with pytest.raises(RuntimeError, match="boom"), db.transaction():
        db.kv.set_many({"a": 1, "b": 2})
        # Without this the test is vacuous: a set_many() that wrote nothing
        # at all would still leave count() == 0 below, so the rollback would
        # not actually be under test. Verified -- stubbing set_many() to a
        # no-op fails here and passed before this line existed.
        assert db.kv.count() == 2
        raise RuntimeError("boom")
    # Reached: pytest.raises swallows the RuntimeError. CodeQL calls this
    # unreachable, but replacing 0 with a wrong value fails the test, so it
    # runs. Its suggested fix -- nesting the two context managers -- is what
    # ruff SIM117 rejects, so the combined form stays.
    assert db.kv.count() == 0
    db.close()


def test_batch_savepoint_sql_matches_the_savepoint_name():
    # The statements reach execute() already built, so no scanner sees SQL
    # assembled at the call. That only holds if they keep naming the savepoint
    # the failure-path tests below assert on.
    assert f"SAVEPOINT {_BATCH_SAVEPOINT}" == _SAVEPOINT_SQL
    assert f"ROLLBACK TO SAVEPOINT {_BATCH_SAVEPOINT}" == _ROLLBACK_TO_SAVEPOINT_SQL
    assert f"RELEASE SAVEPOINT {_BATCH_SAVEPOINT}" == _RELEASE_SAVEPOINT_SQL
    assert _BATCH_SAVEPOINT == "_kv_batch"


def test_get_many_raises_when_cleanup_aborts_the_callers_transaction(kv_store, caplog):
    # A DELETE that aborts the whole transaction -- a trigger running
    # RAISE(ROLLBACK, ...) -- destroys the savepoint with it, so ROLLBACK TO
    # SAVEPOINT fails and the engine rollback then finds nothing open and
    # succeeds. get_many() must not return normally there: the caller's
    # transaction has silently ended and its earlier writes are gone.
    kv_store.set("dead", "no", ttl=-1)
    kv_store._e.execute(
        "CREATE TRIGGER _kv_abort BEFORE DELETE ON _kv"
        " BEGIN SELECT RAISE(ROLLBACK, 'cleanup abort'); END"
    )

    kv_store._e.execute("BEGIN")
    kv_store._e.execute(
        "INSERT OR REPLACE INTO _kv (key, value, expires_at) VALUES (?, ?, ?)",
        ("earlier", '"write"', None),
    )

    with (
        caplog.at_level("WARNING", logger="edb.core.keyvalue"),
        pytest.raises(sqlite3.Error),
    ):
        kv_store.get_many(["dead"])

    # The trigger's ROLLBACK ended the caller's transaction, taking the earlier
    # write with it. The point of raising is that the caller is told.
    assert kv_store._e.conn.in_transaction is False
    rows = kv_store._e.fetchall("SELECT key FROM _kv WHERE key = 'earlier'")
    assert rows == []
    assert "rolling back" in caplog.text


def test_get_many_expired_delete_inside_explicit_begin(kv_store):
    kv_store.set("alive", "yes", ttl=10)
    kv_store.set("dead", "no", ttl=-1)
    kv_store._e.execute("BEGIN")
    assert kv_store.get_many(["alive", "dead"]) == {"alive": "yes"}
    # The caller's transaction is still open and still the caller's to end.
    assert kv_store._e.conn.in_transaction
    kv_store._e.execute("COMMIT")
    rows = kv_store._e.fetchall("SELECT key FROM _kv")
    assert [r["key"] for r in rows] == ["alive"]


def test_set_many_failure_inside_transaction_keeps_earlier_writes(kv_store):
    kv_store._e.execute("BEGIN")
    kv_store.set("a", 1)
    failing = _FailingEngine(
        kv_store._e, lambda sql: sql.startswith("INSERT OR REPLACE")
    )
    real = kv_store._e
    kv_store._e = failing
    with pytest.raises(RuntimeError, match="injected failure"):
        kv_store.set_many({"b": 2})
    kv_store._e = real
    # Only set_many's own work is undone; the caller's transaction survives.
    assert real.conn.in_transaction
    real.execute("COMMIT")
    assert kv_store.get("a") == 1
    assert kv_store.get("b") is None


class _NullRowCursor:
    def fetchone(self):
        return None


class _NullCountEngine:
    """Engine stub whose COUNT query returns no row at all."""

    def __init__(self, real):
        self._real = real

    def execute(self, sql, params=()):
        if sql.startswith("SELECT COUNT(*)"):
            return _NullRowCursor()
        return self._real.execute(sql, params)

    def commit(self):
        return self._real.commit()


def test_count_without_row_is_zero(kv_store):
    kv_store._e = _NullCountEngine(kv_store._e)
    assert kv_store.count() == 0


def test_clear_returns_deleted_count(kv_store):
    kv_store.set_many({"a": 1, "b": 2, "c": 3})
    assert kv_store.clear() == 3
    assert kv_store.count() == 0
    assert kv_store.clear() == 0


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        ("user_", ["user_1"]),
        ("a%", ["a%b"]),
        ("User", ["User_2"]),
        ("user", ["user_1", "userX", "users"]),
        ("café:", ["café:1"]),
        ("nope", []),
    ],
)
def test_list_keys_prefix_is_literal_and_case_sensitive(kv_store, prefix, expected):
    for key in ["user_1", "userX", "User_2", "users", "a%b", "abc", "café:1", "cafe:1"]:
        kv_store.set(key, 1)

    assert sorted(kv_store.list_keys(prefix)) == sorted(expected)


def test_list_keys_prefix_skips_expired_keys(kv_store):
    kv_store.set("job_live", 1, ttl=10)
    kv_store.set("job_dead", 1, ttl=-1)

    assert kv_store.list_keys("job_") == ["job_live"]


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        ("a\x00", ["a\x00b"]),
        ("\ud7ff", ["\ud7ffx"]),
        ("\U0010ffff", ["\U0010ffff", "\U0010ffffz"]),
        ("k\U0010ffff", ["k\U0010ffff1"]),
        ("\U0001f600", ["\U0001f600!"]),
        ("\\", ["\\x"]),
    ],
)
def test_list_keys_prefix_edge_characters(kv_store, prefix, expected):
    keys = [
        "a",
        "a\x00b",
        "ab",
        "\ud7ffx",
        "\ue000",
        "\U0010ffff",
        "\U0010ffffz",
        "k\U0010ffff1",
        "l",
        "\U0001f600!",
        "\U0001f601",
        "\\x",
        "]",
    ]
    for key in keys:
        kv_store.set(key, 1)

    assert sorted(kv_store.list_keys(prefix)) == sorted(expected)


def test_list_keys_empty_prefix_lists_every_live_key(kv_store):
    for key in ["a", "B", "\U0010ffff"]:
        kv_store.set(key, 1)
    kv_store.set("gone", 1, ttl=-1)

    assert sorted(kv_store.list_keys("")) == sorted(["a", "B", "\U0010ffff"])


# Paging (eDB#260): GET /kv/keys pages through list_keys(), so the keys come back
# in a fixed order and limit/offset are applied in SQL.
def test_list_keys_returns_keys_in_key_order(kv_store):
    for key in ["b", "a", "c", "B"]:
        kv_store.set(key, 1)
    assert kv_store.list_keys() == ["B", "a", "b", "c"]


def test_list_keys_pages_cover_every_key_once(kv_store):
    keys = [f"k{i:02d}" for i in range(25)]
    for key in reversed(keys):
        kv_store.set(key, 1)
    pages = [kv_store.list_keys(limit=10, offset=offset) for offset in (0, 10, 20)]
    assert [len(page) for page in pages] == [10, 10, 5]
    assert [key for page in pages for key in page] == keys
    assert kv_store.list_keys(limit=10, offset=25) == []


def test_list_keys_pages_within_a_prefix_and_skips_expired_keys(kv_store):
    for key in ["job_a", "job_b", "job_c", "job_d", "other"]:
        kv_store.set(key, 1)
    kv_store.set("job_aa", 1, ttl=-1)
    assert kv_store.list_keys("job_", limit=2) == ["job_a", "job_b"]
    assert kv_store.list_keys("job_", limit=2, offset=2) == ["job_c", "job_d"]


def test_list_keys_without_limit_returns_every_key(kv_store):
    for i in range(1500):
        kv_store.set(f"k{i:04d}", 1)
    assert len(kv_store.list_keys()) == 1500
    assert kv_store.list_keys(limit=0) == []


@pytest.mark.parametrize(
    "kwargs", [{"limit": -1}, {"offset": -1}, {"limit": 2**63}, {"offset": 2**63}]
)
def test_list_keys_rejects_a_limit_or_offset_out_of_range(kv_store, kwargs):
    # 2**63 does not fit SQLite's INTEGER and used to raise OverflowError.
    with pytest.raises(ValueError, match="must be between 0 and"):
        kv_store.list_keys(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit": "-1"},
        {"limit": -1.0},
        {"limit": 1.5},
        {"limit": 2.0},
        {"offset": "2"},
        {"limit": True},
    ],
)
def test_list_keys_rejects_a_limit_or_offset_that_is_not_an_int(kv_store, kwargs):
    # A float or bool in range reached SQLite: 2.0 was read as 2 and True as 1, and
    # 1.5 failed there. "-1" and -1.0 were already refused by the range check.
    with pytest.raises(TypeError, match="must be an int"):
        kv_store.list_keys(**kwargs)


def test_list_keys_accepts_the_largest_sqlite_integer(kv_store):
    kv_store.set("a", 1)
    assert kv_store.list_keys(limit=2**63 - 1) == ["a"]
    assert kv_store.list_keys(offset=2**63 - 1) == []


@pytest.mark.parametrize(
    ("prefix", "upper"),
    [
        ("user_", "user`"),
        ("\ud7ff", "\ue000"),
        ("a\U0010ffff", "b"),
        ("\U0010ffff\U0010ffff", None),
    ],
)
def test_prefix_upper_bound(prefix, upper):
    assert _prefix_upper_bound(prefix) == upper


def test_set_many_is_committed(tmp_path):
    path = str(tmp_path / "kv.db")
    engine = StorageEngine(path)
    KeyValueStore(engine).set_many({"a": 1, "b": 2})
    engine.close()

    assert KeyValueStore(StorageEngine(path)).get_many(["a", "b"]) == {"a": 1, "b": 2}


def test_set_many_can_be_called_twice(kv_store):
    kv_store.set_many({"a": 1})
    kv_store.set_many({"b": 2})
    assert kv_store.count() == 2


def test_get_many_expired_delete_is_committed(tmp_path):
    path = str(tmp_path / "kv.db")
    engine = StorageEngine(path)
    kv = KeyValueStore(engine)
    kv.set("alive", "yes", ttl=10)
    kv.set("dead", "no", ttl=-1)
    kv.get_many(["alive", "dead"])
    engine.close()

    rows = StorageEngine(path).fetchall("SELECT key FROM _kv")
    assert [r["key"] for r in rows] == ["alive"]


def test_exists_is_true_for_a_key_holding_none(kv_store):
    kv_store.set("k", None)
    assert kv_store.exists("k") is True


def test_exists_is_false_for_missing_and_expired_keys(kv_store):
    kv_store.set("old", "x", ttl=-1)
    assert kv_store.exists("missing") is False
    assert kv_store.exists("old") is False


class _WritesBeforeDelete:
    """Engine wrapper that stores "new" under `key` just before the first DELETE,
    as another request can between a read of an expired key and its delete."""

    def __init__(self, real, key):
        self._real = real
        self._key = key
        self._written = False

    def execute(self, sql, params=()):
        if sql.startswith("DELETE FROM _kv") and not self._written:
            self._written = True
            self._real.execute(
                "INSERT OR REPLACE INTO _kv (key, value, expires_at) VALUES (?, ?, NULL)",
                (self._key, '"new"'),
            )
        return self._real.execute(sql, params)

    def commit(self):
        return self._real.commit()

    def owning(self):
        # The store marks its own transactions through the engine (eDB#267).
        return self._real.owning()


def test_get_returns_a_value_written_after_it_read_the_expired_one():
    engine = StorageEngine(":memory:")
    store = KeyValueStore(engine)
    store.set("k", "old", ttl=-1)

    # Same data, but this store's engine slips a write in between the read of
    # the expired row and the delete that follows it.
    # cast: the wrapper only has to satisfy the execute/commit calls
    # KeyValueStore makes, which is the point of the test; it is not a
    # StorageEngine and should not have to be one.
    racing = KeyValueStore(cast(StorageEngine, _WritesBeforeDelete(engine, "k")))

    # The delete must leave the replacement alone, and the caller must be told
    # about it: answering None here reports the key as holding null while
    # exists() says the key is there.
    assert racing.get("k") == "new"
    assert store.get("k") == "new"
    assert store.exists("k") is True


def test_get_many_keeps_a_value_written_after_it_read_the_expired_one():
    engine = StorageEngine(":memory:")
    store = KeyValueStore(engine)
    store.set("k", "old", ttl=-1)

    # cast: the wrapper only has to satisfy the execute/commit calls
    # KeyValueStore makes, which is the point of the test; it is not a
    # StorageEngine and should not have to be one.
    racing = KeyValueStore(cast(StorageEngine, _WritesBeforeDelete(engine, "k")))

    # get_many() answers from its own snapshot, so the key stays absent from
    # this result; the point is that the cleanup does not destroy the new value.
    assert racing.get_many(["k"]) == {}
    assert store.get("k") == "new"


def test_get_many_deletes_expired_keys_that_fill_sqlites_bind_limit():
    engine = StorageEngine(":memory:")
    limit = 50
    engine.conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, limit)
    store = KeyValueStore(engine)

    # Exactly as many keys as the SELECT in get_many() is allowed to bind. The
    # cleanup DELETE binds `now` on top of the keys, so naming them all in one
    # statement is one variable too many: SQLite raises, the handler rolls back
    # and swallows it, and every expired row stays in the table for good.
    keys = [f"k{i}" for i in range(limit)]
    store.set_many({k: "v" for k in keys}, ttl=-1)
    assert engine.execute("SELECT COUNT(*) AS c FROM _kv").fetchone()["c"] == limit

    assert store.get_many(keys) == {}

    # count() and list_keys() both hide expired rows, so ask the table itself.
    assert engine.execute("SELECT COUNT(*) AS c FROM _kv").fetchone()["c"] == 0
    assert store.prune_expired() == 0
