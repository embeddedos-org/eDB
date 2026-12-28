"""Logins and registrations are audited with the client's address."""

PASSWORD = "Admin@12345678!"


def test_auth_events_carry_the_client_address(app_client):
    app_client.post("/auth/register", json={"username": "alice", "password": PASSWORD})
    app_client.post("/auth/login", json={"username": "alice", "password": "wrong"})
    app_client.post("/auth/login", json={"username": "alice", "password": PASSWORD})
    logs = app_client.app.state.edb.audit.get_logs(event_type="auth", limit=3)
    # TestClient connects as "testclient".
    assert [(entry["action"], entry["ip_address"]) for entry in logs] == [
        ("login_success", "testclient"),
        ("login_failed", "testclient"),
        ("user_registered", "testclient"),
    ]
