"""Unit tests for edb.core.tables and StorageEngine.backup_problem() (eDB#317).

edb.core.tables lists the tables eDB creates for itself, for code that has to
recognise an eDB database file. The stores and the auth, audit and token modules
still spell those names in their own SQL, so these tests fail if a rename leaves
the list behind.
"""

import sqlite3

import pytest

from edb.auth import token_blacklist, users
from edb.core import tables
from edb.core.database import Database
from edb.core.engine import StorageEngine
from edb.security import audit


def _table_names(path):
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {name for (name,) in rows}
    finally:
        conn.close()


def test_core_tables_are_the_ones_a_database_creates(tmp_path):
    path = str(tmp_path / "edb.db")
    Database(path).close()
    created = {name for name in _table_names(path) if not name.startswith("sqlite_")}
    # FTS indexes are virtual tables named _fts_<index>; none exist yet.
    assert created == set(tables.CORE_TABLES)


def test_api_tables_match_the_modules_that_create_them():
    assert tables.USERS_TABLE == users.USERS_TABLE
    assert tables.AUDIT_TABLE == audit.AUDIT_TABLE
    assert tables.BLACKLIST_TABLE == token_blacklist.BLACKLIST_TABLE
    assert set(tables.EDB_TABLES) == set(tables.CORE_TABLES) | set(tables.API_TABLES)


def test_a_database_and_its_backup_are_usable(tmp_path):
    path = str(tmp_path / "edb.db")
    db = Database(path)
    db.kv.set("k", "v")
    backup = str(tmp_path / "backup.db")
    db.engine.backup(backup)
    db.close()
    assert StorageEngine.backup_problem(path) is None
    assert StorageEngine.backup_problem(backup) is None


def test_a_database_with_writes_still_in_its_wal_is_refused(tmp_path):
    # The check opens the file immutable, which ignores a -wal; a live database
    # would otherwise be judged on its older main file alone.
    path = str(tmp_path / "live.db")
    db = Database(path)
    db.kv.set_many({f"k{i}": "x" * 100 for i in range(50)})
    try:
        assert (tmp_path / "live.db-wal").stat().st_size > 0
        problem = StorageEngine.backup_problem(path)
        assert problem is not None
        assert problem.startswith("it has writes in ")
        assert problem.endswith("live.db-wal that are not in the file itself")
    finally:
        db.close()
    # Closing checkpoints the -wal into the file, which is then usable.
    assert StorageEngine.backup_problem(path) is None


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"hello\n", "file is not a database"),
        (b"", "it holds none of eDB's tables"),
    ],
)
def test_a_file_that_is_not_an_edb_database_is_refused(tmp_path, content, reason):
    path = tmp_path / "file.db"
    path.write_bytes(content)
    assert StorageEngine.backup_problem(str(path)) == reason


def test_another_programs_sqlite_file_is_refused(tmp_path):
    path = str(tmp_path / "other.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE places (url TEXT)")
    conn.commit()
    conn.close()
    assert StorageEngine.backup_problem(path) == "it holds none of eDB's tables"


def test_the_check_opens_the_file_read_only(tmp_path):
    # Checking a file must not create a -wal or -journal beside it.
    path = tmp_path / "edb.db"
    Database(str(path)).close()
    before = sorted(p.name for p in tmp_path.iterdir())
    assert StorageEngine.backup_problem(str(path)) is None
    assert sorted(p.name for p in tmp_path.iterdir()) == before
