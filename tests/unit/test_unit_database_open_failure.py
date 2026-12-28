"""A Database that cannot be set up does not leave a connection behind."""

import sqlite3

import pytest

from edb.core import database
from edb.core.database import Database


def test_the_engine_is_closed_when_a_store_fails(tmp_path, monkeypatch):
    path = str(tmp_path / "x.db")
    raw = sqlite3.connect(path)
    raw.execute("CREATE VIEW _kv AS SELECT 1 AS a")
    raw.close()
    engines = []
    real = database.StorageEngine

    def recording(*args):
        engines.append(real(*args))
        return engines[-1]

    monkeypatch.setattr(database, "StorageEngine", recording)
    with pytest.raises(sqlite3.Error):
        Database(path)
    # close() forgets every connection it closed.
    assert engines[0].current_conn is None
