"""Starting the API removes keys whose TTL has passed."""

import logging
import sqlite3

from edb.api.dependencies import AppState
from edb.config import EDBConfig
from edb.core.database import Database
from edb.core.keyvalue import KeyValueStore


def config(path):
    return EDBConfig(db_path=path, jwt_secret="s" * 40, encryption_key="k" * 40)


def test_expired_keys_are_removed_and_live_ones_kept(tmp_path):
    path = str(tmp_path / "x.db")
    with Database(path) as db:
        db.kv.set("expired", 1, ttl=-1)
        db.kv.set("live", 2, ttl=3600)
        db.kv.set("forever", 3)
    state = AppState(config(path))
    rows = state.database.engine.fetchall("SELECT key FROM _kv ORDER BY key")
    state.database.close()
    assert [row["key"] for row in rows] == ["forever", "live"]


def test_a_failure_does_not_stop_the_start(tmp_path, monkeypatch, caplog):
    def locked(self):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(KeyValueStore, "prune_expired", locked)
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        AppState(config(str(tmp_path / "x.db"))).database.close()
    assert "Skipped removing expired keys at startup: database is locked" in caplog.text
