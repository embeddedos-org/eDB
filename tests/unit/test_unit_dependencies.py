"""Unit tests for src/edb/api/dependencies.py (eDB#88).

The functions every authenticated request goes through: revocation_keys(),
the AppState getters, get_current_user(), require_permission() and
require_admin(). They are called directly here, without an HTTP client, so
the unit job measures them; the integration tests reach them only through
routes.
"""

import time

import jwt
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials

from edb.api.dependencies import (
    AppState,
    get_app_state,
    get_audit,
    get_current_user,
    get_database,
    get_jwt_handler,
    get_user_manager,
    require_admin,
    require_permission,
    revocation_keys,
)
from edb.auth.models import Permission, Role, UserCreate
from edb.config import EDBConfig

PASSWORD = "Writer@12345678!"


@pytest.fixture
def state(tmp_path):
    config = EDBConfig(
        db_path=str(tmp_path / "deps.db"), jwt_secret="test-secret-key-minimum-32-bytes-ok!"
    )
    app_state = AppState(config)
    yield app_state
    app_state.database.close()


@pytest.fixture
def writer(state):
    """A read-write user and an access token for them."""
    user = state.user_manager.create_user(
        UserCreate(username="writer", password=PASSWORD, role=Role.READ_WRITE)
    )
    token = state.jwt_handler.create_access_token(user.id, "writer", Role.READ_WRITE.value)
    return user, token


def _bearer(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _signed(state, token, **changes):
    """``token`` re-signed with eDB's key after changing some of its claims."""
    payload = state.jwt_handler.verify_token(token)
    payload.update(changes)
    return jwt.encode(payload, state.config.jwt_secret, algorithm="HS256")


# ── revocation_keys() ─────────────────────────────────────────────────────


def test_revocation_keys_of_a_good_payload():
    assert revocation_keys({"jti": "j1", "sub": "u1", "iat": 5}) == ("j1", "u1", 5)


def test_revocation_keys_default_iat_is_zero():
    assert revocation_keys({"jti": "j1", "sub": "u1"}) == ("j1", "u1", 0)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"sub": "u1", "iat": 5},
        {"jti": "", "sub": "u1", "iat": 5},
        {"jti": ["j1"], "sub": "u1", "iat": 5},
        {"jti": "j1", "iat": 5},
        {"jti": "j1", "sub": "", "iat": 5},
        {"jti": "j1", "sub": {"id": 1}, "iat": 5},
        {"jti": "j1", "sub": "u1", "iat": True},
        {"jti": "j1", "sub": "u1", "iat": "5"},
        {"jti": "j1", "sub": "u1", "iat": 5.0},
    ],
)
def test_revocation_keys_of_an_uncheckable_payload_is_none(payload):
    assert revocation_keys(payload) is None


# ── AppState and its getters ──────────────────────────────────────────────


def test_the_getters_return_the_states_services(state):
    app = FastAPI()
    app.state.edb = state
    assert get_app_state(Request({"type": "http", "app": app})) is state
    assert get_database(state) is state.database
    assert get_jwt_handler(state) is state.jwt_handler
    assert get_user_manager(state) is state.user_manager
    assert get_audit(state) is state.audit


# ── get_current_user() ────────────────────────────────────────────────────


def _status_and_detail(excinfo):
    return excinfo.value.status_code, excinfo.value.detail


async def test_a_valid_token_gives_its_payload_with_the_current_role(state, writer):
    user, token = writer
    payload = await get_current_user(state, _bearer(token))
    assert payload["sub"] == user.id
    assert payload["username"] == "writer"
    assert payload["role"] == Role.READ_WRITE.value


async def test_the_role_is_read_from_the_database_not_the_token(state, writer):
    user, token = writer
    state.user_manager.update_role(user.id, Role.READ_ONLY)
    payload = await get_current_user(state, _bearer(token))
    assert payload["role"] == Role.READ_ONLY.value


async def test_no_token_is_401(state):
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, None)
    assert _status_and_detail(excinfo) == (401, "Missing authentication token")
    assert excinfo.value.headers == {"WWW-Authenticate": "Bearer"}


async def test_a_token_that_does_not_verify_is_401(state):
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer("not-a-jwt"))
    assert _status_and_detail(excinfo) == (401, "Invalid or expired token")


async def test_a_token_signed_with_another_key_is_401(state, writer):
    user, _ = writer
    other = AppState(
        EDBConfig(db_path=":memory:", jwt_secret="another-secret-key-of-32-bytes-ok!!")
    )
    token = other.jwt_handler.create_access_token(user.id, "writer", Role.READ_WRITE.value)
    other.database.close()
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(token))
    assert _status_and_detail(excinfo) == (401, "Invalid or expired token")


async def test_a_revoked_token_is_401(state, writer):
    _, token = writer
    state.token_blacklist.revoke(state.jwt_handler.verify_token(token)["jti"])
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(token))
    assert _status_and_detail(excinfo) == (401, "Invalid or expired token")


async def test_a_token_from_before_revoke_all_for_user_is_401(state, writer):
    user, token = writer
    # Issued 10 s ago: a token from before the cutoff is revoked on purpose
    # (see TokenBlacklist.is_revoked_for_user()).
    earlier = _signed(state, token, iat=int(time.time()) - 10)
    state.token_blacklist.revoke_all_for_user(user.id)
    # Minted after the cutoff, so its iat is at/after the cutoff second by
    # construction. The fixture token cannot be used here: it only survives
    # when it happens to land in the same wall-clock second as the cutoff,
    # and on a slow runner the second ticks between fixture and revoke_all.
    fresh = state.jwt_handler.create_access_token(user.id, "writer", Role.READ_WRITE.value)
    assert (await get_current_user(state, _bearer(fresh)))["sub"] == user.id
    token = earlier
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(token))
    assert _status_and_detail(excinfo) == (401, "Invalid or expired token")


async def test_a_token_whose_claims_cannot_be_checked_is_401(state, writer):
    _, token = writer
    # A non-string jti is refused before it reaches the blacklist query.
    forged = _signed(state, token, jti=["not", "a", "string"])
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(forged))
    assert _status_and_detail(excinfo) == (401, "Invalid or expired token")


async def test_a_refresh_token_is_401(state, writer):
    user, _ = writer
    refresh = state.jwt_handler.create_refresh_token(user.id)
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(refresh))
    assert _status_and_detail(excinfo) == (401, "Invalid token type")


async def test_a_deactivated_user_is_401(state, writer):
    user, token = writer
    state.user_manager.deactivate_user(user.id)
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(token))
    assert _status_and_detail(excinfo) == (401, "User not found or inactive")


async def test_a_user_who_no_longer_exists_is_401(state):
    token = state.jwt_handler.create_access_token("no-such-id", "ghost", "admin")
    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(state, _bearer(token))
    assert _status_and_detail(excinfo) == (401, "User not found or inactive")


# ── require_permission() and require_admin() ──────────────────────────────


async def test_require_permission_passes_a_role_that_has_it(state):
    check = require_permission(Permission.DB_WRITE)
    user = {"sub": "u1", "role": Role.READ_WRITE.value}
    assert await check(state, user) is user


async def test_require_permission_refuses_a_role_that_lacks_it(state):
    check = require_permission(Permission.DB_WRITE)
    with pytest.raises(HTTPException) as excinfo:
        await check(state, {"sub": "u1", "role": Role.READ_ONLY.value})
    assert _status_and_detail(excinfo) == (403, "Permission denied: db:write")


async def test_require_permission_refuses_a_payload_without_a_role(state):
    check = require_permission(Permission.DB_READ)
    with pytest.raises(HTTPException) as excinfo:
        await check(state, {"sub": "u1"})
    assert excinfo.value.status_code == 403


async def test_require_admin_passes_an_admin_and_refuses_anyone_else(state):
    check = require_admin()
    admin = {"sub": "u1", "role": Role.ADMIN.value}
    assert await check(state, admin) is admin
    with pytest.raises(HTTPException) as excinfo:
        await check(state, {"sub": "u2", "role": Role.READ_WRITE.value})
    assert _status_and_detail(excinfo) == (
        403,
        f"Permission denied: {Permission.ADMIN_USERS.value}",
    )
