"""GET /admin/users/{user_id} returns one user without the password hash."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_one_user_is_returned(app_client, auth):
    login = {"username": "alice", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=login).json()
    app_client.delete(f"/admin/users/{user['id']}", headers=auth)
    response = app_client.get(f"/admin/users/{user['id']}", headers=auth)
    assert response.json() == {**user, "is_active": False}
    assert response.json() in app_client.get("/admin/users", headers=auth).json()


def test_an_unknown_id_is_a_404(app_client, auth):
    response = app_client.get("/admin/users/nobody", headers=auth)
    assert (response.status_code, response.json()) == (404, {"detail": "User not found"})


def test_only_an_admin_may(app_client):
    login = {"username": "reader", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=login).json()
    token = app_client.post("/auth/login", json=login).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert app_client.get(f"/admin/users/{user['id']}", headers=headers).status_code == 403
