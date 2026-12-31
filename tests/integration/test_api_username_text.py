"""A username has no white space around it."""

import json

import pytest

PASSWORD = "Good@12345678!"


def _register(client, username):
    body = json.dumps({"username": username, "password": PASSWORD})
    headers = {"Content-Type": "application/json"}
    return client.post("/auth/register", content=body, headers=headers)


@pytest.mark.parametrize("username", ["   ", " bob", "bob ", "\tbob\n", "ab"])
def test_refused(app_client, username):
    assert _register(app_client, username).status_code == 422


@pytest.mark.parametrize("username", ["bob", "Ada Lovelace", "zo\u00eb"])
def test_accepted_and_can_log_in(app_client, username):
    assert _register(app_client, username).json()["username"] == username
    login = {"username": username, "password": PASSWORD}
    assert app_client.post("/auth/login", json=login).status_code == 200
