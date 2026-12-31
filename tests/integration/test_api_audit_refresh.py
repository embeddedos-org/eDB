"""A token refresh is audited, a refused one is not reported as one."""

def test_a_refresh_is_audited(app_client):
    login = {"username": "admin", "password": "Admin@12345678!"}
    tokens = app_client.post("/auth/login", json=login).json()
    body = {"refresh_token": tokens["refresh_token"]}
    assert app_client.post("/auth/refresh", json=body).status_code == 200
    assert app_client.post("/auth/refresh", json=body).status_code == 401  # single use
    logs = app_client.app.state.edb.audit.get_logs(event_type="auth")
    refreshed = [entry for entry in logs if entry["action"] == "token_refreshed"]
    assert [entry["username"] for entry in refreshed] == ["admin"]
