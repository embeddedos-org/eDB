"""POST /sql/execute refuses what api-reference.md says it refuses."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.mark.parametrize(
    ("sql", "status"),
    [
        ("SELECT * FROM _edb_users", 403),
        ("CREATE VIEW v AS SELECT 1", 403),
        ("ATTACH 'x.db' AS x", 403),
        ("VACUUM", 403),
        ("PRAGMA foreign_keys = OFF", 403),
        ("BEGIN", 400),
        ("SELECT 1; SELECT 2", 400),
        ("SELECT 1", 200),
    ],
)
def test_as_an_admin(app_client, auth, sql, status):
    response = app_client.post("/sql/execute", json={"sql": sql}, headers=auth)
    assert response.status_code == status


def test_a_read_write_user_may_not(app_client, auth):
    login = {"username": "writer", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=login).json()
    app_client.put(f"/admin/users/{user['id']}/role", json={"role": "read_write"}, headers=auth)
    token = app_client.post("/auth/login", json=login).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    response = app_client.post("/sql/execute", json={"sql": "SELECT 1"}, headers=headers)
    assert response.json() == {"detail": "Permission denied: db:raw_sql"}
