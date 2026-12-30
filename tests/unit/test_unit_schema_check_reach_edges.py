# SPDX-License-Identifier: MIT
"""Edge cases of find_internal_reach() and is_internal_table() (eDB#334).

tests/unit/test_unit_schema_check.py covers srpatcha's view and trigger, quoted
names, nested views, missing tables and the CLI and startup reports. These
cover what the docstring promises and nothing checks yet: the name rule's
boundaries, a trigger that only reaches an internal table through a view (the
view is reported, not the trigger), an internal table read only from a
subquery, CTE or WHEN clause, several internal tables in one object, a trigger
on a view whose INSERT/DELETE probes fail as expected, a table whose column
names need quoting, and that the result is immutable.
"""

import dataclasses
import sqlite3

import pytest

from edb.core.schema_check import InternalReach, find_internal_reach, is_internal_table


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(
        """
        CREATE TABLE _edb_users (username TEXT, password_hash TEXT, role TEXT);
        CREATE TABLE _edb_audit_log (id INTEGER PRIMARY KEY, action TEXT);
        CREATE TABLE _kv (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT);
        """
    )
    yield c
    c.close()


@pytest.mark.parametrize(
    "name, internal",
    [
        ("_", True),
        ("_kv", True),
        ("sqlite_stat1", True),
        ("Sqlite_Sequence", True),
        ("sqlite", False),
        ("sqlitefoo", False),
        ("", False),
        ("items_", False),
        ("my_sqlite_x", False),
        ("edb_users", False),
    ],
)
def test_the_internal_name_rule_at_its_boundaries(name, internal):
    assert is_internal_table(name) is internal


def test_a_trigger_that_reaches_an_internal_table_only_through_a_view_is_not_blamed(conn):
    conn.executescript(
        """
        CREATE VIEW staff AS SELECT username FROM _edb_users;
        CREATE TABLE copied (u TEXT);
        CREATE TRIGGER copy AFTER INSERT ON items BEGIN
            INSERT INTO copied SELECT username FROM staff;
        END;
        """
    )
    assert find_internal_reach(conn) == [InternalReach("view", "staff", ("_edb_users",))]


def test_an_internal_table_read_from_a_subquery_or_cte_is_found(conn):
    conn.executescript(
        """
        CREATE VIEW sub AS SELECT name FROM items
            WHERE EXISTS (SELECT 1 FROM _edb_users WHERE role = 'admin');
        CREATE VIEW cte AS WITH s AS (SELECT value FROM _kv) SELECT * FROM s;
        """
    )
    assert find_internal_reach(conn) == [
        InternalReach("view", "cte", ("_kv",)),
        InternalReach("view", "sub", ("_edb_users",)),
    ]


def test_an_internal_table_read_only_in_a_triggers_when_clause_is_found(conn):
    conn.executescript(
        """
        CREATE TABLE log (id INTEGER);
        CREATE TRIGGER spy AFTER DELETE ON items
            WHEN (SELECT count(*) FROM _edb_users) > 0
        BEGIN
            INSERT INTO log VALUES (old.id);
        END;
        """
    )
    assert find_internal_reach(conn) == [InternalReach("trigger", "spy", ("_edb_users",))]


def test_several_internal_tables_are_listed_once_each_in_name_order(conn):
    conn.executescript(
        """
        CREATE TRIGGER many AFTER INSERT ON _kv BEGIN
            DELETE FROM _edb_users;
            DELETE FROM _edb_audit_log;
            UPDATE _edb_users SET role = 'x';
        END;
        """
    )
    assert find_internal_reach(conn) == [
        InternalReach("trigger", "many", ("_edb_audit_log", "_edb_users", "_kv"))
    ]


def test_a_harmless_instead_of_update_trigger_on_a_view_is_not_reported(conn):
    # The probe's INSERT and DELETE on the view fail with "cannot modify ...
    # because it is a view"; that is expected, not a reason to report it.
    conn.executescript(
        """
        CREATE TABLE log (id INTEGER);
        CREATE VIEW item_names AS SELECT id, name FROM items;
        CREATE TRIGGER rename INSTEAD OF UPDATE ON item_names BEGIN
            UPDATE items SET name = new.name WHERE id = old.id;
        END;
        """
    )
    assert find_internal_reach(conn) == []


def test_a_harmful_instead_of_delete_trigger_on_a_view_is_reported(conn):
    conn.executescript(
        """
        CREATE VIEW item_names AS SELECT id, name FROM items;
        CREATE TRIGGER purge INSTEAD OF DELETE ON item_names BEGIN
            DELETE FROM _edb_audit_log;
        END;
        """
    )
    assert find_internal_reach(conn) == [InternalReach("trigger", "purge", ("_edb_audit_log",))]


def test_a_trigger_on_a_table_with_awkward_column_names_is_probed(conn):
    # The UPDATE probe sets every column to itself, so each name must be quoted.
    conn.executescript(
        """
        CREATE TABLE "odd table" ("a b" TEXT, "c""d" TEXT, "select" INTEGER);
        CREATE TRIGGER odd AFTER UPDATE ON "odd table" BEGIN DELETE FROM _kv; END;
        """
    )
    assert find_internal_reach(conn) == [InternalReach("trigger", "odd", ("_kv",))]


def test_a_report_entry_cannot_be_changed(conn):
    conn.execute("CREATE VIEW staff AS SELECT * FROM _edb_users")
    [entry] = find_internal_reach(conn)
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.tables = ()  # type: ignore[misc]
    assert entry.tables == ("_edb_users",)
