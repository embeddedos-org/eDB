"""insert() reports what SQLite did, not one row every time."""

from edb.core.database import Database


def test_a_row_the_trigger_skips_is_not_counted():
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE t (v INTEGER)")
        db.engine.execute(
            "CREATE TRIGGER g BEFORE INSERT ON t WHEN NEW.v < 0"
            " BEGIN SELECT RAISE(IGNORE); END"
        )
        stored = db.sql.insert("t", {"v": 1})
        skipped = db.sql.insert("t", {"v": -1})
        assert (stored.affected_rows, stored.last_insert_id) == (1, 1)
        assert (skipped.affected_rows, skipped.last_insert_id) == (0, 0)
        assert db.sql.count("t") == 1
