"""A pathlib.Path means the same database as its text."""

import threading
from pathlib import Path

from edb.core.database import Database


def test_a_memory_path_is_shared_by_all_threads():
    seen = []
    with Database(Path(":memory:")) as db:
        db.kv.set("a", 1)
        thread = threading.Thread(target=lambda: seen.append(db.kv.get("a")))
        thread.start()
        thread.join()
    assert seen == [1]


def test_a_file_path_opens_the_file(tmp_path):
    path = tmp_path / "x.db"
    with Database(path) as db:
        db.kv.set("a", 1)
        assert repr(db) == f"Database(path={str(path)!r})"
    with Database(str(path)) as db:
        assert db.kv.get("a") == 1
