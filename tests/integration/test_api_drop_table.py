"""DELETE /sql/tables/{table_name} drops a table, for admins only."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def create(client, auth, name="t"):
    column = {"name": "v", "col_type": "TEXT"}
    client.post("/sql/tables", json={"name": name, "columns": [column]}, headers=auth)


def test_the_table_is_dropped_and_audited(app_client, auth):
    create(app_client, auth)
    create(app_client, auth, "kept")
    response = app_client.delete("/sql/tables/t", headers=auth)
    assert (response.status_code, response.json()) == (200, {"message": "Table 't' dropped"})
    assert app_client.get("/sql/tables", headers=auth).json() == {"tables": ["kept"]}
    entry = app_client.app.state.edb.audit.get_logs(limit=1)[0]
    assert (entry["action"], entry["details"]) == ("table_dropped", {"table": "t"})


def test_what_cannot_be_dropped(app_client, auth):
    app_client.app.state.edb.database.engine.execute("CREATE VIEW v AS SELECT 1")
    codes = {
        name: app_client.delete(f"/sql/tables/{name}", headers=auth).status_code
        for name in ("nope", "_kv", "_edb_users", "sqlite_sequence", "v", "a b")
    }
    assert codes == {
        "nope": 404, "_kv": 403, "_edb_users": 403, "sqlite_sequence": 403, "v": 403, "a b": 404
    }


def test_only_an_admin_may(app_client, auth):
    create(app_client, auth)
    login = {"username": "writer", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=login).json()
    app_client.put(f"/admin/users/{user['id']}/role", json={"role": "read_write"}, headers=auth)
    token = app_client.post("/auth/login", json=login).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert app_client.delete("/sql/tables/t", headers=headers).status_code == 403
