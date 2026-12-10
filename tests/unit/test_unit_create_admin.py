"""EDB_CREATE_ADMIN creates an admin at startup (eDB#383).

It was accepted by EDBConfig and read by nothing, and there was no setting for
the admin's username or password: `edb admin create` was the only way to get
the first admin.
"""

import pytest
from pydantic import ValidationError

from edb.api.dependencies import AppState
from edb.auth.models import Role, UserCreate
from edb.auth.users import UserManager
from edb.config import EDBConfig
from edb.core.engine import StorageEngine

SECRET = "x" * 40
PASSWORD = "Start-Admin-Pw1"


@pytest.fixture(autouse=True)
def _no_outside_settings(monkeypatch, tmp_path):
    # Only the settings a test passes: none from the environment or a .env file.
    for name in ("EDB_CREATE_ADMIN", "EDB_ADMIN_USERNAME", "EDB_ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def _config(tmp_path, **settings):
    return EDBConfig(db_path=str(tmp_path / "edb.db"), jwt_secret=SECRET, **settings)


def _admin_config(tmp_path, **settings):
    values = {"create_admin": True, "admin_username": "root", "admin_password": PASSWORD}
    return _config(tmp_path, **(values | settings))


def _admins(state):
    rows = state.database.engine.fetchall(
        "SELECT username FROM _edb_users WHERE role = ? AND is_active = 1",
        (Role.ADMIN.value,),
    )
    return [row["username"] for row in rows]


def test_the_configured_admin_is_created_and_can_log_in(tmp_path):
    state = AppState(_admin_config(tmp_path))
    assert _admins(state) == ["root"]
    assert state.user_manager.authenticate("root", PASSWORD) is not None
    entries = state.audit.get_logs(event_type="admin")
    assert [(e["action"], e["username"]) for e in entries] == [("admin_created_at_startup", "root")]
    assert PASSWORD not in str(entries)
    state.database.close()


def test_a_restart_neither_adds_an_admin_nor_resets_the_password(tmp_path):
    AppState(_admin_config(tmp_path)).database.close()
    state = AppState(_admin_config(tmp_path, admin_password="Other-Admin-Pw2"))
    assert _admins(state) == ["root"]
    assert state.user_manager.authenticate("root", PASSWORD) is not None
    assert state.user_manager.authenticate("root", "Other-Admin-Pw2") is None
    # Only the first start created the admin.
    assert len(state.audit.get_logs(event_type="admin")) == 1
    state.database.close()


def test_an_existing_admin_is_kept_and_no_other_is_created(tmp_path):
    state = AppState(_config(tmp_path))
    state.user_manager.create_user(
        UserCreate(username="boss", password="Boss-Admin-Pw1", role=Role.ADMIN)
    )
    state.database.close()
    state = AppState(_admin_config(tmp_path))
    assert _admins(state) == ["boss"]
    state.database.close()


def test_a_username_taken_by_another_user_stops_startup(tmp_path):
    state = AppState(_config(tmp_path))
    state.user_manager.create_user(
        UserCreate(username="root", password="Reader-User-Pw1", role=Role.READ_ONLY)
    )
    state.database.close()
    with pytest.raises(RuntimeError, match=r"EDB_CREATE_ADMIN.*already exists") as e:
        AppState(_admin_config(tmp_path))
    assert PASSWORD not in str(e.value)


def test_a_second_worker_finds_the_admin_the_first_created(tmp_path, monkeypatch):
    # Both workers saw no admin; the first created it, so the second's insert
    # finds the username taken. That is not an error.
    AppState(_admin_config(tmp_path)).database.close()

    calls = []

    def lost_the_race(self, username, password):
        calls.append(username)
        raise ValueError(f"Username '{username}' already exists")

    # The second worker looked for an admin before the first created it.
    monkeypatch.setattr(UserManager, "list_users", lambda self: [])
    monkeypatch.setattr(UserManager, "ensure_admin_exists", lost_the_race)
    state = AppState(_admin_config(tmp_path))
    assert calls == ["root"]
    assert _admins(state) == ["root"]
    state.database.close()


def test_nothing_is_created_by_default(tmp_path):
    state = AppState(_config(tmp_path, admin_username="root", admin_password=PASSWORD))
    assert _admins(state) == []
    state.database.close()


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"admin_username": ""}, "needs EDB_ADMIN_USERNAME"),
        ({"admin_username": "   "}, "needs EDB_ADMIN_USERNAME"),
        ({"admin_username": "ab"}, "3 to 50 characters"),
        ({"admin_username": "a" * 51}, "3 to 50 characters"),
        ({"admin_password": ""}, "needs EDB_ADMIN_PASSWORD"),
        ({"admin_password": "weak-but-long-pw"}, "EDB_ADMIN_PASSWORD: Password too weak"),
    ],
)
def test_a_missing_or_weak_credential_stops_startup(tmp_path, settings, message):
    config = _admin_config(tmp_path, **settings)
    with pytest.raises(RuntimeError, match=message) as e:
        AppState(config)
    assert "weak-but-long-pw" not in str(e.value)


@pytest.mark.parametrize(
    "settings",
    [{"admin_username": "", "admin_password": ""}, {"admin_password": "weak-but-long-pw"}],
)
def test_with_an_admin_already_there_the_credentials_are_not_needed(tmp_path, settings):
    # A deployment that kept EDB_CREATE_ADMIN=true from before, when it did
    # nothing, and already has its admin, keeps starting.
    UserManager(StorageEngine(str(tmp_path / "edb.db"))).ensure_admin_exists("first", PASSWORD)
    state = AppState(_admin_config(tmp_path, **settings))
    assert _admins(state) == ["first"]
    state.database.close()


def test_a_deactivated_admin_does_not_count(tmp_path):
    # It cannot log in, so with only such an admin left the configured one is
    # created, and its credentials are checked. deactivate_user() refuses the
    # last active admin, so the database is set up as one left that way.
    engine = StorageEngine(str(tmp_path / "edb.db"))
    UserManager(engine).ensure_admin_exists("first", PASSWORD)
    engine.execute("UPDATE _edb_users SET is_active = 0 WHERE username = 'first'")
    engine.commit()
    engine.close()
    with pytest.raises(RuntimeError, match="needs EDB_ADMIN_PASSWORD"):
        AppState(_admin_config(tmp_path, admin_password=""))
    state = AppState(_admin_config(tmp_path))
    assert _admins(state) == ["root"]
    state.database.close()


def test_spaces_around_the_username_are_not_part_of_it(tmp_path):
    state = AppState(_admin_config(tmp_path, admin_username="  root  "))
    assert _admins(state) == ["root"]
    state.database.close()
    # Without the spaces, "  a  " is one character: too short.
    (tmp_path / "other").mkdir()
    with pytest.raises(RuntimeError, match="3 to 50 characters"):
        AppState(_admin_config(tmp_path / "other", admin_username="  a  "))


def test_the_settings_are_read_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("EDB_CREATE_ADMIN", "true")
    monkeypatch.setenv("EDB_ADMIN_USERNAME", "root")
    monkeypatch.setenv("EDB_ADMIN_PASSWORD", PASSWORD)
    state = AppState(_config(tmp_path))
    assert _admins(state) == ["root"]
    state.database.close()


def test_the_password_is_never_shown(tmp_path):
    config = _admin_config(tmp_path)
    assert PASSWORD not in repr(config)
    assert PASSWORD not in str(config.model_dump())
    # A settings error does not quote the value it was given: here the password,
    # given as a list instead of a string.
    with pytest.raises(ValidationError) as e:
        EDBConfig(admin_password=[PASSWORD], jwt_secret=SECRET)  # type: ignore[arg-type]
    assert "EDB_ADMIN_PASSWORD" in str(e.value) or "admin_password" in str(e.value)
    assert PASSWORD not in str(e.value)
