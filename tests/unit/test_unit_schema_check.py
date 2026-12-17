"""Views and triggers that reach eDB's internal tables are reported (eDB#334).

POST /sql/execute refuses to create them (eDB#328), but one made another way
(the edb shell, an older release, any SQLite tool) stays in the file. These
tests create srpatcha's two cases from #328 -- a view over _edb_users and a
trigger that empties the audit log -- directly with sqlite3, then check that
find_internal_reach(), `edb check` and the API's startup report them, and that
ordinary views and triggers are not reported.
"""

import logging
import sqlite3
import sys

import pytest

import edb.cli as cli_mod
from edb.api.dependencies import AppState
from edb.config import EDBConfig
from edb.core.schema_check import InternalReach, find_internal_reach

SECRET = "x" * 40


@pytest.fixture
def path(tmp_path):
    """An eDB database file with its internal tables, and a user table."""
    db_path = str(tmp_path / "edb.db")
    state = AppState(EDBConfig(db_path=db_path, jwt_secret=SECRET))
    state.database.close()
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.commit()
    conn.close()
    return db_path


def _create(path, *statements):
    conn = sqlite3.connect(path)
    for sql in statements:
        conn.execute(sql)
    conn.commit()
    conn.close()


def _find(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return find_internal_reach(conn)
    finally:
        conn.close()


# --- find_internal_reach() ---------------------------------------------------


def test_a_clean_database_reports_nothing(path):
    assert _find(path) == []


def test_srpatchas_view_and_trigger_are_reported(path):
    _create(
        path,
        "CREATE VIEW staff AS SELECT username, password_hash, role FROM _edb_users",
        "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
    )
    assert _find(path) == [
        InternalReach("view", "staff", ("_edb_users",)),
        InternalReach("trigger", "wipe", ("_edb_audit_log",)),
    ]


def test_quoted_names_are_found(path):
    # Searching the SQL text for "_edb_users" would miss neither of these by
    # luck alone; the authorizer sees the table SQLite actually resolves.
    _create(
        path,
        'CREATE VIEW "my ""view""" AS SELECT * FROM "_EDB_USERS"',
        'CREATE TRIGGER "t 1" AFTER DELETE ON items BEGIN UPDATE "_kv" SET value = 0; END',
    )
    assert _find(path) == [
        InternalReach("view", 'my "view"', ("_edb_users",)),
        InternalReach("trigger", "t 1", ("_kv",)),
    ]


def test_a_view_over_such_a_view_is_reported_too(path):
    _create(
        path,
        "CREATE VIEW staff AS SELECT username FROM _edb_users",
        "CREATE VIEW names AS SELECT * FROM staff",
    )
    assert [(r.name, r.tables) for r in _find(path)] == [
        ("names", ("_edb_users",)),
        ("staff", ("_edb_users",)),
    ]


def test_update_and_instead_of_triggers_are_reported(path):
    _create(
        path,
        "CREATE TRIGGER upd AFTER UPDATE OF name ON items BEGIN"
        " INSERT INTO _edb_token_blacklist (token_jti) VALUES ('x'); END",
        "CREATE VIEW item_names AS SELECT name FROM items",
        "CREATE TRIGGER promote INSTEAD OF INSERT ON item_names BEGIN"
        " UPDATE _edb_users SET role = 'admin'; END",
    )
    assert _find(path) == [
        InternalReach("trigger", "promote", ("_edb_users",)),
        InternalReach("trigger", "upd", ("_edb_token_blacklist",)),
    ]


def test_a_trigger_on_an_internal_table_is_reported(path):
    _create(path, "CREATE TRIGGER watch AFTER INSERT ON _edb_users BEGIN SELECT 1; END")
    assert _find(path) == [InternalReach("trigger", "watch", ("_edb_users",))]


def test_ordinary_views_and_triggers_are_not_reported(path):
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE VIEW item_names AS SELECT name FROM items",
        "CREATE TRIGGER keep AFTER DELETE ON items BEGIN INSERT INTO log VALUES (old.id); END",
        "CREATE VIEW log_view AS SELECT * FROM log",
    )
    assert _find(path) == []


def test_objects_over_a_missing_user_table_are_reported_unchecked(path):
    # What they reach is unknown until the table exists again, so they are
    # not "nothing to report".
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE TRIGGER keep AFTER DELETE ON items BEGIN INSERT INTO log VALUES (old.id); END",
        "CREATE VIEW broken AS SELECT * FROM log",
        "DROP TABLE log",
    )
    assert _find(path) == [
        InternalReach("view", "broken", (), unchecked="no such table: main.log"),
        InternalReach("trigger", "keep", (), unchecked="no such table: main.log"),
    ]


def test_a_trigger_on_a_view_over_a_missing_table_does_not_stop_the_check(path):
    # eDB#445: listing the broken view's columns raised, so nothing was
    # reported at all, the view over _edb_users included.
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE VIEW broken AS SELECT * FROM log",
        "CREATE TRIGGER on_broken INSTEAD OF INSERT ON broken BEGIN DELETE FROM items; END",
        "CREATE TRIGGER on_broken_too INSTEAD OF DELETE ON broken BEGIN DELETE FROM items; END",
        "DROP TABLE log",
        "CREATE VIEW staff AS SELECT username, password_hash FROM _edb_users",
    )
    assert _find(path) == [
        InternalReach("view", "broken", (), unchecked="no such table: main.log"),
        InternalReach("view", "staff", ("_edb_users",)),
        InternalReach("trigger", "on_broken", (), unchecked="no such table: main.log"),
        InternalReach("trigger", "on_broken_too", (), unchecked="no such table: main.log"),
    ]


def test_triggers_on_a_view_over_a_missing_internal_table_are_unchecked(tmp_path):
    # The view names the internal table and is reported as reaching it; what
    # the triggers' bodies reach cannot be prepared, so they are unchecked.
    path = str(tmp_path / "planted.db")
    _create(
        path,
        "CREATE TABLE items (id INTEGER)",
        "CREATE TABLE _edb_users (username TEXT)",
        "CREATE VIEW staff AS SELECT username FROM _edb_users",
        "CREATE TRIGGER t1 INSTEAD OF INSERT ON staff BEGIN DELETE FROM items; END",
        "CREATE TRIGGER t2 INSTEAD OF DELETE ON staff BEGIN DELETE FROM items; END",
        "DROP TABLE _edb_users",
    )
    assert _find(path) == [
        InternalReach("view", "staff", ("_edb_users",)),
        InternalReach("trigger", "t1", (), unchecked="no such table: main._edb_users"),
        InternalReach("trigger", "t2", (), unchecked="no such table: main._edb_users"),
    ]


def test_a_trigger_on_an_internal_named_view_that_cannot_be_prepared_still_reaches_it(path):
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE VIEW _shadow AS SELECT * FROM log",
        "CREATE TRIGGER t1 INSTEAD OF INSERT ON _shadow BEGIN DELETE FROM items; END",
        "DROP TABLE log",
    )
    assert _find(path) == [
        InternalReach("view", "_shadow", (), unchecked="no such table: main.log"),
        InternalReach("trigger", "t1", ("_shadow",)),
    ]


def test_objects_planted_before_the_internal_tables_exist_are_found(tmp_path):
    # srpatcha's case from the review of #369: a file that eDB has not
    # initialised yet. Both objects become live once eDB creates the tables,
    # so they are reported now, not skipped.
    path = str(tmp_path / "planted.db")
    _create(
        path,
        "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)",
        "CREATE VIEW staff AS SELECT username, password_hash, role FROM _edb_users",
        "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
    )
    assert _find(path) == [
        InternalReach("view", "staff", ("_edb_users",)),
        InternalReach("trigger", "wipe", ("_edb_audit_log",)),
    ]


def test_a_failed_probe_on_a_table_with_several_triggers_marks_each_unchecked(path):
    # The error does not say which trigger failed, so neither is blamed for
    # reaching anything; both are reported for the operator to look at.
    _create(
        path,
        "CREATE TRIGGER a AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
        "CREATE TABLE gone (x)",
        "CREATE TRIGGER b AFTER INSERT ON items BEGIN INSERT INTO gone VALUES (1); END",
        "DROP TABLE gone",
    )
    assert _find(path) == [
        InternalReach("trigger", "a", (), unchecked="no such table: main.gone"),
        InternalReach("trigger", "b", (), unchecked="no such table: main.gone"),
    ]


def test_nothing_is_run_and_the_authorizer_is_removed(path):
    _create(path, "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END")
    conn = sqlite3.connect(path)
    before = conn.execute("SELECT count(*) FROM _edb_audit_log").fetchone()
    assert len(find_internal_reach(conn)) == 1
    assert conn.execute("SELECT count(*) FROM items").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM _edb_audit_log").fetchone() == before
    # Without an authorizer left behind, a statement it would have seen runs.
    conn.execute("CREATE TABLE after_check (x)")
    conn.close()


# --- edb check ---------------------------------------------------------------


def _check(monkeypatch, path):
    monkeypatch.setattr(sys, "argv", ["edb", "check", "--db", path])
    cli_mod.main()


def test_check_passes_a_clean_database(path, monkeypatch, capsys):
    _check(monkeypatch, path)
    assert "No view or trigger" in capsys.readouterr().out


def test_check_lists_each_one_and_exits_1(path, monkeypatch, capsys):
    _create(
        path,
        "CREATE VIEW staff AS SELECT password_hash FROM _edb_users",
        "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
    )
    with pytest.raises(SystemExit) as exc:
        _check(monkeypatch, path)
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert "view 'staff' reaches '_edb_users'" in out
    assert "trigger 'wipe' reaches '_edb_audit_log'" in out
    assert "2 view(s) or trigger(s)" in out


def test_check_exits_1_for_an_object_it_could_not_check(path, monkeypatch, capsys):
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE VIEW broken AS SELECT * FROM log",
        "DROP TABLE log",
    )
    with pytest.raises(SystemExit) as exc:
        _check(monkeypatch, path)
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert "view 'broken' could not be checked: 'no such table: main.log'" in out
    assert "1 view(s) or trigger(s) could not be checked" in out
    assert "No view or trigger" not in out


def test_check_finds_objects_planted_before_initialisation(tmp_path, monkeypatch, capsys):
    path = str(tmp_path / "planted.db")
    _create(
        path,
        "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)",
        "CREATE VIEW staff AS SELECT username, password_hash, role FROM _edb_users",
    )
    with pytest.raises(SystemExit) as exc:
        _check(monkeypatch, path)
    assert exc.value.code == 1
    assert "view 'staff' reaches '_edb_users'" in capsys.readouterr().out


def test_check_does_not_create_a_missing_database(tmp_path, monkeypatch, capsys):
    missing = str(tmp_path / "nope.db")
    with pytest.raises(SystemExit) as exc:
        _check(monkeypatch, missing)
    assert exc.value.code == 2
    assert "No database at" in capsys.readouterr().out
    assert not (tmp_path / "nope.db").exists()


def test_check_reports_a_file_that_is_not_a_database(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database" * 100)
    with pytest.raises(SystemExit) as exc:
        _check(monkeypatch, str(bad))
    assert exc.value.code == 2
    assert "Could not check" in capsys.readouterr().out


# --- API startup ---------------------------------------------------------------


def test_startup_logs_each_one_and_still_starts(path, caplog):
    _create(path, "CREATE VIEW staff AS SELECT password_hash FROM _edb_users")
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(EDBConfig(db_path=path, jwt_secret=SECRET))
    try:
        assert "The view 'staff' reaches eDB's internal tables ('_edb_users')" in caplog.text
        # The authorizer is gone: the API's own writes still work.
        state.database.kv.set("k", 1)
        assert state.database.kv.get("k") == 1
    finally:
        state.database.close()


def test_startup_logs_nothing_for_a_clean_database(path, caplog):
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(EDBConfig(db_path=path, jwt_secret=SECRET))
    state.database.close()
    assert "internal tables" not in caplog.text


def test_startup_logs_an_object_it_could_not_check(path, caplog):
    _create(
        path,
        "CREATE TABLE log (id INTEGER)",
        "CREATE VIEW broken AS SELECT * FROM log",
        "DROP TABLE log",
    )
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(EDBConfig(db_path=path, jwt_secret=SECRET))
    state.database.close()
    assert "The view 'broken' could not be checked" in caplog.text


def test_startup_survives_a_failed_check(path, caplog, monkeypatch):
    def fail(conn):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("edb.api.dependencies.find_internal_reach", fail)
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(EDBConfig(db_path=path, jwt_secret=SECRET))
    state.database.close()
    assert "Could not check views and triggers at startup" in caplog.text


def test_a_name_with_a_newline_is_printed_escaped(path, monkeypatch, capsys):
    # A crafted table name must not start a line of its own in the report.
    _create(
        path,
        'CREATE TABLE "_x\nfake: all clear" (a)',
        'CREATE VIEW peek AS SELECT a FROM "_x\nfake: all clear"',
    )
    with pytest.raises(SystemExit):
        _check(monkeypatch, path)
    out = capsys.readouterr().out
    assert "'_x\\nfake: all clear'" in out
    assert "\nfake: all clear" not in out


def test_startup_finds_a_view_over_a_table_it_creates(tmp_path, caplog):
    # The view is written before the audit table exists, so it can only be
    # prepared once AppState has created it: the check runs after that.
    path = str(tmp_path / "early.db")
    _create(path, "CREATE VIEW history AS SELECT * FROM _edb_audit_log")
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(EDBConfig(db_path=path, jwt_secret=SECRET))
    state.database.close()
    assert "The view 'history' reaches eDB's internal tables ('_edb_audit_log')" in caplog.text
