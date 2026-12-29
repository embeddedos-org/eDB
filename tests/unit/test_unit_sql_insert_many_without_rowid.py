# SPDX-License-Identifier: MIT
"""RelationalStore.insert_many() reports no inserted id for a WITHOUT ROWID table.

A WITHOUT ROWID table has no rowid, and inserting into one leaves SQLite's
last_insert_rowid() unchanged, so insert_many() reported the id of the
previous insert on the connection, possibly a row of another table.
"""

from edb.core.database import Database


def _tables(db: Database) -> None:
    db.sql.execute_raw("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT)")
    db.sql.execute_raw("CREATE TABLE tags (name TEXT PRIMARY KEY) WITHOUT ROWID")


def test_without_rowid_table_reports_no_id_after_another_tables_insert(db: Database) -> None:
    _tables(db)
    assert db.sql.insert("orders", {"item": "x"}).last_insert_id == 1
    result = db.sql.insert_many("tags", [{"name": "red"}, {"name": "blue"}])
    assert result.last_insert_id == 0
    assert result.affected_rows == 2
    assert sorted(r["name"] for r in db.sql.select("tags").rows) == ["blue", "red"]


def test_rowid_table_still_reports_its_last_id(db: Database) -> None:
    _tables(db)
    db.sql.insert_many("tags", [{"name": "red"}])
    assert db.sql.insert_many("orders", [{"item": "x"}, {"item": "y"}]).last_insert_id == 2


def test_inside_a_transaction(db: Database) -> None:
    _tables(db)
    with db.transaction():
        db.sql.insert("orders", {"item": "x"})
        assert db.sql.insert_many("tags", [{"name": "red"}]).last_insert_id == 0
