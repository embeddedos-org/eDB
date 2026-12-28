"""Every 401 names the authentication scheme."""

import pytest


@pytest.fixture
def refresh_token(app_client):
    login = {"username": "admin", "password": "Admin@12345678!"}
    return app_client.post("/auth/login", json=login).json()["refresh_token"]


def test_each_401_has_the_challenge(app_client, refresh_token):
    spent = {"refresh_token": refresh_token}
    responses = [
        app_client.get("/kv/a"),
        app_client.get("/kv/a", headers={"Authorization": "Bearer nonsense"}),
        app_client.get("/kv/a", headers={"Authorization": f"Bearer {refresh_token}"}),
        app_client.post("/auth/login", json={"username": "a", "password": "b"}),
        app_client.post("/auth/refresh", json={"refresh_token": "nonsense"}),
        [app_client.post("/auth/refresh", json=spent) for _ in range(2)][1],
    ]
    assert [r.status_code for r in responses] == [401] * 6
    assert [r.headers.get("www-authenticate") for r in responses] == ["Bearer"] * 6
