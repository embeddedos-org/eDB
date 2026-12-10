"""POST /auth/password: a change overtaken by another one is refused (eDB#403)."""

from edb.auth.users import UserManager
from edb.core.engine import StorageEngine

ADMIN = {"username": "admin", "password": "Admin@12345678!"}


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_a_change_overtaken_by_another_is_refused(app_client, monkeypatch, request):
    state = app_client.app.state.edb
    token = app_client.post("/auth/login", json=ADMIN).json()["access_token"]
    user_id = state.user_manager.get_by_username("admin").id
    # Another request, on its own connection, as another worker would be.
    # Closed below even if an assertion fails, so the app_client teardown can
    # delete the database file on Windows.
    other_engine = StorageEngine(state.config.db_path)
    request.addfinalizer(other_engine.close)
    other = UserManager(other_engine)
    real_hash = state.user_manager._hash_password

    def hash_while_another_change_completes(password):
        assert other.change_password(user_id, ADMIN["password"], "Other-New-Pw-77!")
        return real_hash(password)

    monkeypatch.setattr(state.user_manager, "_hash_password", hash_while_another_change_completes)
    resp = app_client.post(
        "/auth/password",
        json={"current_password": ADMIN["password"], "new_password": "Mine-New-Pw-88!"},
        headers=_auth(token),
    )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "Wrong current password"
    monkeypatch.undo()
    # The other change is the one in force.
    login = app_client.post(
        "/auth/login", json={"username": "admin", "password": "Other-New-Pw-77!"}
    )
    assert login.status_code == 200
    login = app_client.post(
        "/auth/login", json={"username": "admin", "password": "Mine-New-Pw-88!"}
    )
    assert login.status_code == 401
