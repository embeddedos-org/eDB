"""get_many() reads more keys than one SQL statement may bind."""

import sqlite3

from edb.core.database import Database


def test_more_keys_than_the_variable_limit():
    with Database(":memory:") as db:
        db.engine.conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 10)
        expected = {f"k{i}": i for i in range(35)}
        db.kv.set_many(expected)
        assert db.kv.get_many([*expected, "missing"]) == expected


def test_expired_keys_in_every_batch_are_left_out_and_deleted():
    with Database(":memory:") as db:
        db.engine.conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 10)
        db.kv.set_many({f"dead{i}": i for i in range(25)}, ttl=-1)
        db.kv.set("live", 1)
        keys = [f"dead{i}" for i in range(25)]
        assert db.kv.get_many([*keys, "live"]) == {"live": 1}
        assert db.engine.fetchone("SELECT COUNT(*) FROM _kv")[0] == 1
