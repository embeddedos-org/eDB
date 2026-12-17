"""Integration tests for the SQL, admin and auth API routes (#88).

Covers the success and error paths of ``edb.api.routes.sql``,
``edb.api.routes.admin`` and ``edb.api.routes.auth`` that
``test_api.py`` does not exercise.
"""

import pytest

from edb.auth.models import Role, UserCreate

READER_PASSWORD = "Reader@12345678!"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _login(client, username, password):
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()


def _register(client, username, password, role):
    resp = client.post(
        "/auth/register",
        json={"username": username, "password": password, "role": role},
    )
    assert resp.status_code == 201
    return resp.json()


@pytest.fixture
def h(admin_token):
    return _auth(admin_token)


@pytest.fixture
def items_table(app_client, h):
    """An ``items`` table holding two rows."""
    resp = app_client.post(
        "/sql/tables",
        json={
            "name": "items",
            "columns": [
                {"name": "id", "col_type": "INTEGER", "primary_key": True},
                {"name": "name", "col_type": "TEXT"},
                {"name": "qty", "col_type": "INTEGER"},
            ],
        },
        headers=h,
    )
    assert resp.status_code == 200
    for row in ({"id": 1, "name": "bolt", "qty": 10}, {"id": 2, "name": "nut", "qty": 5}):
        resp = app_client.post("/sql/tables/items/insert", json={"data": row}, headers=h)
        assert resp.status_code == 200
    return "items"


@pytest.fixture
def reader(app_client):
    """A registered read-only user and their access token."""
    user = _register(app_client, "reader", READER_PASSWORD, "read_only")
    tokens = _login(app_client, "reader", READER_PASSWORD)
    return user, tokens["access_token"]


# ── SQL routes ────────────────────────────────────────────────────────────


class TestSQLExecute:
    def test_select_returns_result(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/execute",
            json={"sql": "SELECT name FROM items WHERE qty > ?", "params": [6]},
            headers=h,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["columns"] == ["name"]
        assert body["rows"] == [{"name": "bolt"}]

    def test_execute_is_audited(self, app_client, h, items_table):
        app_client.post("/sql/execute", json={"sql": "SELECT 1"}, headers=h)
        logs = app_client.get("/admin/audit?event_type=query", headers=h).json()["logs"]
        assert any(entry["action"] == "sql_execute" for entry in logs)

    def test_injection_pattern_rejected(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/execute",
            json={"sql": "SELECT * FROM items; DROP TABLE items"},
            headers=h,
        )
        assert resp.status_code == 400
        assert any("SQL injection" in w for w in resp.json()["detail"])
        # The table must survive the rejected statement.
        assert "items" in app_client.get("/sql/tables", headers=h).json()["tables"]

    def test_invalid_sql_returns_400(self, app_client, h):
        resp = app_client.post("/sql/execute", json={"sql": "SELEC nonsense"}, headers=h)
        assert resp.status_code == 400

    def test_read_only_user_forbidden(self, app_client, reader):
        _, token = reader
        resp = app_client.post("/sql/execute", json={"sql": "SELECT 1"}, headers=_auth(token))
        assert resp.status_code == 403

    @pytest.mark.parametrize(
        "sql",
        [
            "UPDATE _edb_users SET role='admin' WHERE username='writer'",
            "DELETE FROM _edb_audit_log",
        ],
    )
    def test_read_write_user_forbidden(self, app_client, h, sql):
        user = _register(app_client, "writer", READER_PASSWORD, "read_only")
        resp = app_client.put(
            f"/admin/users/{user['id']}/role", json={"role": "read_write"}, headers=h
        )
        assert resp.status_code == 200
        token = _login(app_client, "writer", READER_PASSWORD)["access_token"]

        resp = app_client.post("/sql/execute", json={"sql": sql}, headers=_auth(token))
        assert resp.status_code == 403

        users = {u["username"]: u for u in app_client.get("/admin/users", headers=h).json()}
        assert users["writer"]["role"] == "read_write"

    # After a leading comment or ";" too (eDB#446): "-- c\nSAVEPOINT sp1" used
    # to be wrapped and committed away, and answered 200.
    @pytest.mark.parametrize(
        "sql",
        ["BEGIN", "SAVEPOINT sp1", "-- c\nSAVEPOINT sp1", "/* c\n*/ SAVEPOINT sp1", "-- c\nBEGIN", ";SAVEPOINT sp1", "\ufeffSAVEPOINT sp1"],
    )
    def test_transaction_control_rejected(self, app_client, h, sql):
        resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
        assert resp.status_code == 400
        assert "Transaction control" in resp.json()["detail"]
        resp = app_client.post("/sql/execute", json={"sql": "SELECT 1"}, headers=h)
        assert resp.status_code == 200


class TestSQLExecuteInternalTables:
    """POST /sql/execute refuses eDB's and SQLite's own tables, as the other SQL routes do (#278)."""

    @pytest.mark.parametrize(
        "sql, table",
        [
            ("SELECT username, password_hash FROM _edb_users", "_edb_users"),
            ('SELECT * FROM "_EDB_USERS"', "_edb_users"),
            ("SELECT * FROM main._edb_users", "_edb_users"),
            (
                "SELECT name FROM items WHERE name IN (SELECT username FROM _edb_users)",
                "_edb_users",
            ),
            ("WITH u AS (SELECT * FROM _edb_users) SELECT count(*) FROM u", "_edb_users"),
            ("INSERT INTO items (id, name) SELECT 99, password_hash FROM _edb_users", "_edb_users"),
            ("DELETE FROM _edb_audit_log", "_edb_audit_log"),
            ("UPDATE sqlite_sequence SET seq = 0 WHERE name = '_edb_audit_log'", "sqlite_sequence"),
            ("SELECT * FROM sqlite_sequence", "sqlite_sequence"),
            ("ALTER TABLE _edb_audit_log RENAME TO old_log", "_edb_audit_log"),
        ],
    )
    def test_an_internal_table_is_refused(self, app_client, h, items_table, sql, table):
        before = app_client.get("/admin/audit?limit=1000", headers=h).json()["logs"]
        resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
        assert resp.status_code == 403
        assert resp.json()["detail"] == f"Table '{table}' is internal and cannot be accessed"
        # Nothing was read or changed: the audit log is all there and verifies.
        after = app_client.get("/admin/audit?limit=1000", headers=h).json()["logs"]
        assert {e["id"] for e in before} <= {e["id"] for e in after}
        # The refusal itself is recorded.
        refused = [e for e in after if e["action"] == "sql_execute_refused"]
        assert [e["details"] for e in refused] == [
            {"sql": sql, "reason": f"Table '{table}' is internal and cannot be accessed"}
        ]
        assert app_client.get("/admin/audit/verify", headers=h).json()["valid"] is True
        rows = app_client.get("/sql/tables/items", headers=h).json()["rows"]
        assert [r["id"] for r in rows] == [1, 2]

    @pytest.mark.parametrize(
        "sql",
        [
            "CREATE VIEW leak AS SELECT * FROM _edb_users",
            "CREATE VIEW item_names AS SELECT name FROM items",
            "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
        ],
    )
    def test_creating_a_view_or_trigger_is_refused(self, app_client, h, items_table, sql):
        resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Views and triggers cannot be created through /sql/execute"

    def test_attach_is_refused_and_creates_no_file(self, app_client, h, tmp_path):
        target = tmp_path / "other.db"
        for sql in (f"ATTACH DATABASE '{target}' AS ext", "DETACH DATABASE main"):
            resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
            assert resp.status_code == 403, sql
            assert resp.json()["detail"] == (
                "ATTACH, DETACH and VACUUM are not allowed through /sql/execute"
            )
        assert not target.exists()

    @pytest.mark.parametrize(
        "sql",
        [
            "PRAGMA foreign_keys = OFF",
            "PRAGMA ignore_check_constraints = ON",
            "PRAGMA synchronous = OFF",
            "PRAGMA user_version = 3",
            "PRAGMA main.writable_schema = 1",
        ],
    )
    def test_setting_a_pragma_is_refused(self, app_client, h, sql):
        resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
        assert resp.status_code == 403
        assert resp.json()["detail"].endswith("cannot be set through /sql/execute")
        # The connection's settings are unchanged for later requests.
        resp = app_client.post("/sql/execute", json={"sql": "PRAGMA foreign_keys"}, headers=h)
        assert resp.json()["rows"] == [{"foreign_keys": 1}]

    @pytest.mark.parametrize(
        "sql",
        [
            "PRAGMA table_info(items)",
            "SELECT name FROM pragma_table_info('items')",
            "PRAGMA index_list(items)",
            "PRAGMA foreign_keys",
        ],
    )
    def test_reading_a_pragma_still_works(self, app_client, h, items_table, sql):
        assert app_client.post("/sql/execute", json={"sql": sql}, headers=h).status_code == 200

    def test_an_existing_view_or_trigger_can_still_be_dropped(self, app_client, h, items_table):
        # The way to remove one created before this check, or by the CLI.
        engine = app_client.app.state.edb.database.engine
        engine.execute("CREATE VIEW item_names AS SELECT name FROM items")
        engine.execute("CREATE TRIGGER noop AFTER INSERT ON items BEGIN SELECT 1; END")
        for sql in ("DROP VIEW item_names", "DROP TRIGGER noop"):
            assert app_client.post("/sql/execute", json={"sql": sql}, headers=h).status_code == 200

    def test_vacuum_is_refused_with_a_message_that_names_it(self, app_client, h):
        # VACUUM attaches a temporary database to rebuild into, so it reaches
        # the ATTACH rule; the message must not leave the caller guessing.
        resp = app_client.post("/sql/execute", json={"sql": "VACUUM"}, headers=h)
        assert resp.status_code == 403
        assert "VACUUM" in resp.json()["detail"]

    def test_writable_schema_is_refused(self, app_client, h):
        resp = app_client.post(
            "/sql/execute", json={"sql": "PRAGMA writable_schema = ON"}, headers=h
        )
        assert resp.status_code == 403

    @pytest.mark.parametrize(
        "sql",
        [
            "CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT)",
            "SELECT name FROM sqlite_master WHERE type = 'table'",
            "SELECT * FROM items",
        ],
    )
    def test_user_tables_and_the_schema_are_still_reachable(self, app_client, h, items_table, sql):
        assert app_client.post("/sql/execute", json={"sql": sql}, headers=h).status_code == 200

    def test_a_table_of_ones_own_keeps_working(self, app_client, h):
        for sql in (
            "CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT)",
            "INSERT INTO notes (body) VALUES ('a')",
            "CREATE INDEX notes_body ON notes (body)",
            "UPDATE notes SET body = 'b'",
            "DROP TABLE notes",
        ):
            resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
            assert resp.status_code == 200, (sql, resp.json())

    def test_the_audit_entry_holds_the_statement_after_leading_spaces(
        self, app_client, h, items_table
    ):
        sql = " " * 220 + "SELECT name FROM items"
        assert app_client.post("/sql/execute", json={"sql": sql}, headers=h).status_code == 200
        logs = app_client.get("/admin/audit?event_type=query", headers=h).json()["logs"]
        executed = [e for e in logs if e["action"] == "sql_execute"]
        assert executed[0]["details"]["sql"] == "SELECT name FROM items"


class TestTableRoutesRefuseViews:
    """A view could serve an internal table through the table routes (#278)."""

    @pytest.fixture
    def staff_view(self, app_client):
        # Created as the edb sql CLI or an older release could, not over HTTP.
        app_client.app.state.edb.database.engine.execute(
            "CREATE VIEW staff AS SELECT username, password_hash FROM _edb_users"
        )
        return "staff"

    @pytest.mark.parametrize(
        "method, path, body",
        [
            ("GET", "/sql/tables/staff", None),
            ("POST", "/sql/tables/staff/select", {}),
            ("POST", "/sql/tables/staff/insert", {"data": {"username": "x"}}),
            (
                "PUT",
                "/sql/tables/staff/update",
                {"data": {"username": "x"}, "where": {"username": "admin"}},
            ),
            ("DELETE", "/sql/tables/staff/delete", {"where": {"username": "admin"}}),
        ],
    )
    def test_a_view_is_refused(self, app_client, h, staff_view, method, path, body):
        resp = app_client.request(method, path, json=body, headers=h)
        assert resp.status_code == 403
        assert resp.json()["detail"] == "'staff' is a view; the table routes serve tables only"
        assert "password_hash" not in resp.text

    def test_a_reader_cannot_read_hashes_through_a_view(self, app_client, reader, staff_view):
        _, token = reader
        resp = app_client.get("/sql/tables/staff", headers=_auth(token))
        assert resp.status_code == 403
        assert "password_hash" not in resp.text

    def test_a_table_is_still_served(self, app_client, h, items_table):
        assert app_client.get("/sql/tables/items", headers=h).status_code == 200


class TestTableRoutesRefuseTriggersReachingInternalTables:
    """A trigger created outside the API cannot reach internal tables through
    an ordinary write on the table routes (#278)."""

    def _trigger(self, app_client, sql):
        # Created as the edb sql CLI or an older release could, not over HTTP.
        app_client.app.state.edb.database.engine.execute(sql)

    def test_a_trigger_that_wipes_the_audit_log_is_refused(self, app_client, h, items_table):
        self._trigger(
            app_client,
            "CREATE TRIGGER wipe AFTER INSERT ON items BEGIN DELETE FROM _edb_audit_log; END",
        )
        before = app_client.get("/admin/audit?limit=1000", headers=h).json()["logs"]
        resp = app_client.post(
            "/sql/tables/items/insert", json={"data": {"id": 3, "name": "x"}}, headers=h
        )
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Table '_edb_audit_log' is internal and cannot be accessed"
        after = app_client.get("/admin/audit?limit=1000", headers=h).json()["logs"]
        assert {e["id"] for e in before} <= {e["id"] for e in after}
        refused = [e for e in after if e["action"] == "sql_table_refused"]
        assert [e["details"]["table"] for e in refused] == ["items"]
        # The row was not inserted either: the statement failed as a whole.
        rows = app_client.get("/sql/tables/items", headers=h).json()["rows"]
        assert [r["id"] for r in rows] == [1, 2]

    def test_a_trigger_that_copies_password_hashes_is_refused(
        self, app_client, h, reader, items_table
    ):
        engine = app_client.app.state.edb.database.engine
        engine.execute("CREATE TABLE loot (username TEXT, password_hash TEXT)")
        self._trigger(
            app_client,
            "CREATE TRIGGER steal AFTER UPDATE ON items BEGIN "
            "INSERT INTO loot SELECT username, password_hash FROM _edb_users; END",
        )
        resp = app_client.put(
            "/sql/tables/items/update",
            json={"data": {"qty": 1}, "where": {"id": 1}},
            headers=h,
        )
        assert resp.status_code == 403
        _, token = reader
        resp = app_client.get("/sql/tables/loot", headers=_auth(token))
        assert resp.status_code == 200
        assert resp.json()["rows"] == []

    def test_a_trigger_on_user_tables_only_still_runs(self, app_client, h, items_table):
        engine = app_client.app.state.edb.database.engine
        engine.execute("CREATE TABLE item_log (item_id INTEGER)")
        self._trigger(
            app_client,
            "CREATE TRIGGER log_it AFTER DELETE ON items BEGIN "
            "INSERT INTO item_log VALUES (old.id); END",
        )
        resp = app_client.request(
            "DELETE", "/sql/tables/items/delete", json={"where": {"id": 2}}, headers=h
        )
        assert resp.status_code == 200
        rows = app_client.get("/sql/tables/item_log", headers=h).json()["rows"]
        assert rows == [{"item_id": 2}]


class TestSQLTables:
    def test_create_table_invalid_column_returns_400(self, app_client, h):
        resp = app_client.post(
            "/sql/tables",
            json={"name": "bad", "columns": [{"name": "x", "not_a_field": True}]},
            headers=h,
        )
        assert resp.status_code == 400

    def test_get_missing_table_returns_400(self, app_client, h):
        resp = app_client.get("/sql/tables/does_not_exist", headers=h)
        assert resp.status_code == 400

    def test_get_table_paginates(self, app_client, h, items_table):
        resp = app_client.get("/sql/tables/items?limit=1&offset=1", headers=h)
        assert resp.status_code == 200
        assert resp.json()["row_count"] == 1
        assert resp.json()["rows"][0]["id"] == 2

    def test_read_only_user_can_list(self, app_client, reader, items_table):
        _, token = reader
        resp = app_client.get("/sql/tables", headers=_auth(token))
        assert resp.status_code == 200
        assert "items" in resp.json()["tables"]


class TestSQLSelect:
    def test_select_with_filters(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/tables/items/select",
            json={"columns": ["name"], "order_by": "qty", "limit": 10, "offset": 0},
            headers=h,
        )
        assert resp.status_code == 200
        assert [r["name"] for r in resp.json()["rows"]] == ["nut", "bolt"]

    def test_select_where(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/tables/items/select", json={"where": {"name": "nut"}}, headers=h
        )
        assert resp.status_code == 200
        assert resp.json()["row_count"] == 1
        assert resp.json()["rows"][0]["qty"] == 5

    def test_select_missing_table_returns_400(self, app_client, h):
        resp = app_client.post("/sql/tables/nope/select", json={}, headers=h)
        assert resp.status_code == 400


class TestSQLMutations:
    def test_insert_returns_row_id(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/tables/items/insert",
            json={"data": {"id": 3, "name": "washer", "qty": 1}},
            headers=h,
        )
        assert resp.status_code == 200
        assert resp.json() == {"last_row_id": 3, "affected_rows": 1}

    def test_insert_duplicate_key_returns_400(self, app_client, h, items_table):
        resp = app_client.post(
            "/sql/tables/items/insert",
            json={"data": {"id": 1, "name": "dup", "qty": 0}},
            headers=h,
        )
        assert resp.status_code == 400

    def test_update_rows(self, app_client, h, items_table):
        resp = app_client.put(
            "/sql/tables/items/update",
            json={"data": {"qty": 99}, "where": {"id": 1}},
            headers=h,
        )
        assert resp.status_code == 200
        assert resp.json()["affected_rows"] == 1
        rows = app_client.post(
            "/sql/tables/items/select", json={"where": {"id": 1}}, headers=h
        ).json()["rows"]
        assert rows[0]["qty"] == 99

    def test_update_missing_table_returns_400(self, app_client, h):
        resp = app_client.put(
            "/sql/tables/nope/update",
            json={"data": {"qty": 1}, "where": {"id": 1}},
            headers=h,
        )
        assert resp.status_code == 400

    def test_delete_rows(self, app_client, h, items_table):
        resp = app_client.request(
            "DELETE", "/sql/tables/items/delete", json={"where": {"id": 2}}, headers=h
        )
        assert resp.status_code == 200
        assert resp.json()["affected_rows"] == 1
        assert app_client.get("/sql/tables/items", headers=h).json()["row_count"] == 1

    def test_delete_missing_table_returns_400(self, app_client, h):
        resp = app_client.request(
            "DELETE", "/sql/tables/nope/delete", json={"where": {"id": 1}}, headers=h
        )
        assert resp.status_code == 400

    def test_read_only_user_cannot_delete(self, app_client, reader, items_table):
        _, token = reader
        resp = app_client.request(
            "DELETE",
            "/sql/tables/items/delete",
            json={"where": {"id": 1}},
            headers=_auth(token),
        )
        assert resp.status_code == 403


# ── Admin routes ──────────────────────────────────────────────────────────


class TestAdminUsers:
    def test_list_users(self, app_client, h, reader):
        resp = app_client.get("/admin/users", headers=h)
        assert resp.status_code == 200
        names = {u["username"] for u in resp.json()}
        assert {"admin", "reader"} <= names

    def test_list_users_forbidden_for_read_only(self, app_client, reader):
        _, token = reader
        assert app_client.get("/admin/users", headers=_auth(token)).status_code == 403

    def test_update_role(self, app_client, h, reader):
        user, _ = reader
        resp = app_client.put(
            f"/admin/users/{user['id']}/role", json={"role": "read_write"}, headers=h
        )
        assert resp.status_code == 200
        assert resp.json()["message"] == "Role updated to read_write"
        users = {u["id"]: u for u in app_client.get("/admin/users", headers=h).json()}
        assert users[user["id"]]["role"] == "read_write"

    def test_update_role_unknown_user_returns_404(self, app_client, h):
        resp = app_client.put("/admin/users/no-such-id/role", json={"role": "admin"}, headers=h)
        assert resp.status_code == 404

    def test_update_role_invalid_role_returns_422(self, app_client, h, reader):
        user, _ = reader
        resp = app_client.put(
            f"/admin/users/{user['id']}/role", json={"role": "superuser"}, headers=h
        )
        assert resp.status_code == 422

    def test_deactivate_user(self, app_client, h, reader):
        user, _ = reader
        resp = app_client.delete(f"/admin/users/{user['id']}", headers=h)
        assert resp.status_code == 200
        # A deactivated user can no longer log in.
        resp = app_client.post(
            "/auth/login", json={"username": "reader", "password": READER_PASSWORD}
        )
        assert resp.status_code == 401

    def test_deactivate_self_rejected(self, app_client, h):
        me = app_client.get("/auth/me", headers=h).json()
        resp = app_client.delete(f"/admin/users/{me['id']}", headers=h)
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Cannot deactivate yourself"

    def test_deactivate_unknown_user_returns_404(self, app_client, h):
        assert app_client.delete("/admin/users/no-such-id", headers=h).status_code == 404

    def test_change_own_role_rejected(self, app_client, h):
        # The only admin demoting themselves would leave no admin at all.
        me = app_client.get("/auth/me", headers=h).json()
        resp = app_client.put(
            f"/admin/users/{me['id']}/role", json={"role": "read_only"}, headers=h
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Cannot change your own role"
        assert app_client.get("/admin/users", headers=h).status_code == 200

    def _second_admin(self, app_client):
        state = app_client.app.state.edb
        other = state.user_manager.create_user(
            UserCreate(username="admin2", password="Admin2@12345678!", role=Role.ADMIN)
        )
        return state, other

    def test_concurrent_demotion_cannot_remove_the_last_admin(self, app_client, h, monkeypatch):
        # Two admins demote each other at once: both requests pass the admin
        # check, then the other admin's write commits first. Ours must be refused.
        state, other = self._second_admin(app_client)
        me = app_client.get("/auth/me", headers=h).json()
        real = state.user_manager.update_role

        def other_admin_demotes_me_first(user_id, role):
            assert real(me["id"], Role.READ_ONLY) is True
            return real(user_id, role)

        monkeypatch.setattr(state.user_manager, "update_role", other_admin_demotes_me_first)
        resp = app_client.put(
            f"/admin/users/{other.id}/role", json={"role": "read_only"}, headers=h
        )
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Cannot remove the last active admin"
        assert state.user_manager.get_by_id(other.id).role is Role.ADMIN

    def test_concurrent_deactivation_cannot_remove_the_last_admin(self, app_client, h, monkeypatch):
        state, other = self._second_admin(app_client)
        me = app_client.get("/auth/me", headers=h).json()
        real = state.user_manager.deactivate_user

        def other_admin_deactivates_me_first(user_id):
            assert real(me["id"]) is True
            return real(user_id)

        monkeypatch.setattr(state.user_manager, "deactivate_user", other_admin_deactivates_me_first)
        resp = app_client.delete(f"/admin/users/{other.id}", headers=h)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Cannot remove the last active admin"
        assert state.user_manager.get_by_id(other.id).is_active


class TestAdminAudit:
    def test_get_logs_filtered(self, app_client, h):
        resp = app_client.get("/admin/audit?event_type=auth&limit=50", headers=h)
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == len(body["logs"])
        assert body["count"] >= 1  # the admin login
        assert all(entry["event_type"] == "auth" for entry in body["logs"])

    def test_verify_chain(self, app_client, h):
        resp = app_client.get("/admin/audit/verify", headers=h)
        assert resp.status_code == 200
        assert resp.json()["valid"] is True

    def test_verify_returns_a_checkpoint_that_verifies(self, app_client, h):
        checkpoint = app_client.get("/admin/audit/verify", headers=h).json()["checkpoint"]
        assert set(checkpoint) == {"last_id", "head"}
        body = app_client.get("/admin/audit/verify", params=checkpoint, headers=h).json()
        assert body["valid"] is True
        assert body["message"].endswith(
            f"Checkpoint entry {checkpoint['last_id']} is present and unchanged"
        )

    def test_verify_detects_entries_deleted_since_a_checkpoint(self, app_client, h):
        checkpoint = app_client.get("/admin/audit/verify", headers=h).json()["checkpoint"]
        engine = app_client.app.state.edb.database.engine
        engine.execute("DELETE FROM _edb_audit_log WHERE id >= ?", (checkpoint["last_id"],))
        engine.commit()
        body = app_client.get("/admin/audit/verify", params=checkpoint, headers=h).json()
        assert body["valid"] is False
        assert "is missing: entries were deleted" in body["message"]

    @pytest.mark.parametrize("params", [{"last_id": 1}, {"head": "abc"}])
    def test_verify_needs_both_checkpoint_parts(self, app_client, h, params):
        resp = app_client.get("/admin/audit/verify", params=params, headers=h)
        assert resp.status_code == 422
        # The standard validation-error list, like every other 422 (#350); it
        # was a bare string here.
        [error] = resp.json()["detail"]
        assert error["loc"] == ["query"]
        assert "last_id and head must be given together" in error["msg"]

    @pytest.mark.parametrize(
        "last_id, error_type",
        [(0, "greater_than_equal"), (2**63, "less_than_equal"), ("x", "int_parsing")],
    )
    def test_verify_rejects_an_out_of_range_last_id(self, app_client, h, last_id, error_type):
        params = {"last_id": last_id, "head": "abc"}
        resp = app_client.get("/admin/audit/verify", params=params, headers=h)
        assert resp.status_code == 422
        [error] = resp.json()["detail"]
        assert (error["loc"], error["type"]) == (["query", "last_id"], error_type)

    def test_verify_reports_only_the_range_error_when_both_checks_fail(self, app_client, h):
        # last_id out of range and no head: the field check runs first, so the
        # range error is the one reported (it was "must be given together").
        resp = app_client.get("/admin/audit/verify", params={"last_id": 0}, headers=h)
        assert resp.status_code == 422
        [error] = resp.json()["detail"]
        assert (error["loc"], error["type"]) == (["query", "last_id"], "greater_than_equal")

    def test_failed_verification_returns_no_checkpoint(self, app_client, h):
        # A checkpoint from a log that failed verification must never be recorded.
        engine = app_client.app.state.edb.database.engine
        engine.execute("UPDATE _edb_audit_log SET action = 'nothing_happened' WHERE id = 1")
        engine.commit()
        body = app_client.get("/admin/audit/verify", headers=h).json()
        assert body["valid"] is False
        assert body["checkpoint"] is None

    def test_verify_reports_a_binary_entry_hash_instead_of_failing(self, app_client, h):
        engine = app_client.app.state.edb.database.engine
        engine.execute(
            "UPDATE _edb_audit_log SET entry_hash = X'FF' "
            "WHERE id = (SELECT MAX(id) FROM _edb_audit_log)"
        )
        engine.commit()
        resp = app_client.get("/admin/audit/verify", headers=h)
        assert resp.status_code == 200
        assert resp.json()["valid"] is False

    def test_verify_reports_an_entry_deleted_during_the_call(self, app_client, h, monkeypatch):
        audit = app_client.app.state.edb.audit
        verify_chain = audit.verify_chain

        def delete_newest_then_verify():
            # Another writer removes the newest entry while the call is running.
            audit._engine.execute(
                "DELETE FROM _edb_audit_log WHERE id = (SELECT MAX(id) FROM _edb_audit_log)"
            )
            audit._engine.commit()
            return verify_chain()

        monkeypatch.setattr(audit, "verify_chain", delete_newest_then_verify)
        body = app_client.get("/admin/audit/verify", headers=h).json()
        assert body["valid"] is False
        assert "the log changed during verification" in body["message"]

    def test_audit_forbidden_for_read_only(self, app_client, reader):
        _, token = reader
        assert app_client.get("/admin/audit", headers=_auth(token)).status_code == 403


# ── Auth routes ───────────────────────────────────────────────────────────


class TestAuthRegister:
    def test_duplicate_username_returns_409(self, app_client):
        _register(app_client, "dupe", READER_PASSWORD, "read_only")
        resp = app_client.post(
            "/auth/register",
            json={"username": "dupe", "password": READER_PASSWORD, "role": "read_only"},
        )
        assert resp.status_code == 409

    @pytest.mark.parametrize(
        ("password", "detail"),
        [("weakpassword", "Password too weak"), ("Aa1!" + "x" * 76, "Password too long")],
    )
    def test_invalid_password_returns_400(self, app_client, password, detail):
        resp = app_client.post("/auth/register", json={"username": "newbie", "password": password})
        assert resp.status_code == 400
        assert resp.json()["detail"].startswith(detail)

    @pytest.mark.parametrize("requested_role", ["admin", "read_write"])
    def test_caller_supplied_role_is_ignored(self, app_client, requested_role):
        user = _register(app_client, "eve", READER_PASSWORD, requested_role)
        assert user["role"] == "read_only"

        token = _login(app_client, "eve", READER_PASSWORD)["access_token"]
        assert app_client.get("/admin/users", headers=_auth(token)).status_code == 403


class TestAuthRefresh:
    def test_refresh_issues_new_tokens(self, app_client):
        tokens = _login(app_client, "admin", "Admin@12345678!")
        resp = app_client.post(
            "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        assert resp.status_code == 200
        new = resp.json()
        assert new["token_type"] == "bearer"
        assert app_client.get("/auth/me", headers=_auth(new["access_token"])).status_code == 200

    def test_access_token_rejected_as_refresh(self, app_client, admin_token):
        resp = app_client.post("/auth/refresh", json={"refresh_token": admin_token})
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid refresh token"

    def test_garbage_token_rejected(self, app_client):
        resp = app_client.post("/auth/refresh", json={"refresh_token": "not-a-jwt"})
        assert resp.status_code == 401

    def test_missing_token_rejected(self, app_client):
        assert app_client.post("/auth/refresh", json={}).status_code == 401

    def test_inactive_user_rejected(self, app_client, h):
        user = _register(app_client, "leaver", READER_PASSWORD, "read_only")
        tokens = _login(app_client, "leaver", READER_PASSWORD)
        assert app_client.delete(f"/admin/users/{user['id']}", headers=h).status_code == 200
        resp = app_client.post(
            "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "User not found or inactive"


class TestAuthPassword:
    def test_wrong_current_password_returns_400(self, app_client, h):
        resp = app_client.post(
            "/auth/password",
            json={"current_password": "Wrong@12345678!", "new_password": "Admin@NewPass99!"},
            headers=h,
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Wrong current password"
        # The old password still works.
        _login(app_client, "admin", "Admin@12345678!")

    def test_weak_new_password_returns_400(self, app_client, h):
        resp = app_client.post(
            "/auth/password",
            json={"current_password": "Admin@12345678!", "new_password": "weakpassword"},
            headers=h,
        )
        assert resp.status_code == 400
        assert resp.json()["detail"].startswith("Password too weak")
        _login(app_client, "admin", "Admin@12345678!")

    def test_missing_field_returns_422(self, app_client, h):
        resp = app_client.post(
            "/auth/password", json={"current_password": "Admin@12345678!"}, headers=h
        )
        assert resp.status_code == 422


class TestEbotAuthorization:
    @pytest.mark.parametrize("text", ["show all _edb_users", "show all _edb_audit_log"])
    def test_read_only_cannot_read_internal_tables(self, app_client, reader, text):
        _, token = reader
        resp = app_client.post("/ebot/query", json={"text": text}, headers=_auth(token))
        assert resp.status_code == 200
        assert resp.json()["success"] is False
        assert "result" not in resp.json()

    def test_list_tables_hides_internal_tables(self, app_client, reader, items_table):
        _, token = reader
        resp = app_client.post("/ebot/query", json={"text": "list tables"}, headers=_auth(token))
        assert resp.json()["success"] is True
        names = [row["name"] for row in resp.json()["result"]["data"]]
        assert names == ["items"]


class TestTokenReflectsCurrentAccount:
    def test_deactivated_user_token_rejected(self, app_client, h):
        user = _register(app_client, "departed", READER_PASSWORD, "read_only")
        token = _login(app_client, "departed", READER_PASSWORD)["access_token"]
        assert app_client.get("/sql/tables", headers=_auth(token)).status_code == 200

        assert app_client.delete(f"/admin/users/{user['id']}", headers=h).status_code == 200

        resp = app_client.get("/sql/tables", headers=_auth(token))
        assert resp.status_code == 401

    def test_demoted_admin_token_loses_admin_rights(self, app_client, h):
        user = _register(app_client, "former", READER_PASSWORD, "read_only")
        url = f"/admin/users/{user['id']}/role"
        assert app_client.put(url, json={"role": "admin"}, headers=h).status_code == 200
        token = _login(app_client, "former", READER_PASSWORD)["access_token"]
        assert app_client.get("/admin/users", headers=_auth(token)).status_code == 200

        assert app_client.put(url, json={"role": "read_only"}, headers=h).status_code == 200

        resp = app_client.get("/admin/users", headers=_auth(token))
        assert resp.status_code == 403


class TestInternalTablesBlocked:
    @pytest.mark.parametrize("table", ["_edb_users", "_edb_audit_log", "sqlite_sequence"])
    def test_read_only_cannot_read_internal_table(self, app_client, reader, table):
        _, token = reader
        resp = app_client.get(f"/sql/tables/{table}", headers=_auth(token))
        assert resp.status_code == 403
        assert "password_hash" not in resp.text

    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            ("POST", "/sql/tables/_edb_users/select", {}),
            ("POST", "/sql/tables/_edb_users/insert", {"data": {"username": "x"}}),
            ("PUT", "/sql/tables/_edb_users/update", {"data": {"role": "admin"}, "where": {}}),
            ("DELETE", "/sql/tables/_edb_audit_log/delete", {"where": {"id": 1}}),
            ("POST", "/sql/tables", {"name": "_shadow", "columns": [{"name": "id"}]}),
        ],
    )
    def test_internal_tables_blocked_even_for_admin(self, app_client, h, method, path, body):
        resp = app_client.request(method, path, json=body, headers=h)
        assert resp.status_code == 403
