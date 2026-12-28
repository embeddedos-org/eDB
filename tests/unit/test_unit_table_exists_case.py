"""table_exists() ignores case, as SQLite's table names do."""

from edb.core.engine import StorageEngine


def test_any_case_finds_the_table():
    engine = StorageEngine(":memory:")
    engine.execute("CREATE TABLE users (id INTEGER)")
    assert engine.table_exists("users")
    assert engine.table_exists("Users")
    assert not engine.table_exists("user")
    assert not engine.table_exists("%")
    engine.close()
