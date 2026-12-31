"""GET /admin/stats counts users without reading them."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_the_count_does_not_list_the_users(app_client, auth, monkeypatch):
    state = app_client.app.state.edb

    def unexpected():
        raise AssertionError("list_users() was called to count the users")

    monkeypatch.setattr(state.user_manager, "list_users", unexpected)
    assert app_client.get("/admin/stats", headers=auth).json()["users"] == 1


def test_deactivated_users_are_counted(app_client):
    users = app_client.app.state.edb.user_manager
    body = {"username": "alice", "password": "Admin@12345678!"}
    user = app_client.post("/auth/register", json=body).json()
    users.deactivate_user(user["id"])
    assert users.count() == len(users.list_users()) == 2
