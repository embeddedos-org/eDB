# SPDX-License-Identifier: MIT
"""RelationalStore.insert() reports no inserted id for a WITHOUT ROWID table.

A WITHOUT ROWID table has no rowid, and an insert into one leaves SQLite's
last_insert_rowid() unchanged, so insert() reported the id of the previous
insert on the connection, possibly a row of another table.
"""

from edb.core.database import Database


def _tables(db: Database) -> None:
    db.sql.execute_raw("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT)")
    db.sql.execute_raw("CREATE TABLE tags (name TEXT PRIMARY KEY) WITHOUT ROWID")


def test_without_rowid_table_reports_no_id_after_another_tables_insert(db: Database) -> None:
    _tables(db)
    assert db.sql.insert("orders", {"item": "x"}).last_insert_id == 1
    result = db.sql.insert("tags", {"name": "red"})
    assert result.last_insert_id == 0
    assert result.affected_rows == 1
    assert db.sql.select("tags").rows == [{"name": "red"}]


def test_rowid_table_still_reports_its_id(db: Database) -> None:
    _tables(db)
    db.sql.insert("tags", {"name": "red"})
    assert db.sql.insert("orders", {"item": "x"}).last_insert_id == 1
    assert db.sql.insert("orders", {"item": "y"}).last_insert_id == 2


def test_table_name_in_another_case(db: Database) -> None:
    _tables(db)
    db.sql.insert("orders", {"item": "x"})
    assert db.sql.insert("TAGS", {"name": "red"}).last_insert_id == 0


def test_inside_a_transaction(db: Database) -> None:
    _tables(db)
    with db.transaction():
        db.sql.insert("orders", {"item": "x"})
        assert db.sql.insert("tags", {"name": "red"}).last_insert_id == 0
