"""Authentication API routes for eDB."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status

from edb.api.dependencies import AppState, get_app_state, get_current_user, revocation_keys
from edb.auth.models import (
    LoginRequest,
    LogoutRequest,
    PasswordChangeRequest,
    Role,
    TokenPair,
    UserCreate,
    UserRegister,
    UserResponse,
)
from edb.auth.users import validate_password_strength

router = APIRouter()


@router.post("/register", response_model=UserResponse, status_code=201)
def register(
    user_data: UserRegister,
    state: Annotated[AppState, Depends(get_app_state)],
) -> UserResponse:
    """Register a new read-only user. Roles are assigned by an admin."""
    # A password that breaks the rules is a bad request; 409 is for a taken username.
    try:
        validate_password_strength(user_data.password)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    try:
        user = state.user_manager.create_user(
            UserCreate(
                username=user_data.username,
                password=user_data.password,
                role=Role.READ_ONLY,
            )
        )
        state.log_audit(
            event_type="auth",
            action="user_registered",
            user_id=user.id,
            username=user.username,
        )
        return user
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e


@router.post("/login", response_model=TokenPair)
def login(
    credentials: LoginRequest,
    state: Annotated[AppState, Depends(get_app_state)],
) -> TokenPair:
    """Authenticate and get access/refresh tokens."""
    user = state.user_manager.authenticate(credentials.username, credentials.password)
    if user is None:
        state.audit.log(
            event_type="auth",
            action="login_failed",
            details={"username": credentials.username},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    tokens = state.jwt_handler.create_token_pair(user.id, user.username, user.role.value)
    state.audit.log(
        event_type="auth",
        action="login_success",
        user_id=user.id,
        username=user.username,
    )
    return TokenPair(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        token_type=tokens["token_type"],
        expires_in=int(tokens["expires_in"]),
    )


@router.post("/refresh", response_model=TokenPair)
def refresh_token(
    refresh_token: dict[str, str],
    state: Annotated[AppState, Depends(get_app_state)],
) -> TokenPair:
    """Refresh access token using a refresh token."""
    token = refresh_token.get("refresh_token", "")
    payload = state.jwt_handler.verify_token(token)

    # Without a usable jti the token could not be retired below, so it would
    # stay reusable; every token eDB issues now carries one.
    keys = revocation_keys(payload)
    if payload is None or payload.get("type") != "refresh" or keys is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    user = state.user_manager.get_by_id(payload.get("sub", ""))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    # After the account check, as in get_current_user(): reactivation writes the
    # revocation cutoff before it sets is_active again (eDB#272).
    if state.token_blacklist.is_revoked(keys[0]) or state.token_blacklist.is_revoked_for_user(
        keys[1], keys[2]
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    # Refresh tokens are single-use: retire this one so a stolen copy cannot
    # keep minting access tokens after its owner has refreshed.
    _revoke(state, payload)
    tokens = state.jwt_handler.create_token_pair(user.id, user.username, user.role.value)
    return TokenPair(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        token_type=tokens["token_type"],
        expires_in=int(tokens["expires_in"]),
    )


@router.get("/me", response_model=UserResponse)
def get_me(
    user: Annotated[dict[str, Any], Depends(get_current_user)],
    state: Annotated[AppState, Depends(get_app_state)],
) -> UserResponse:
    """Get current authenticated user's profile."""
    db_user = state.user_manager.get_by_id(user["sub"])
    if db_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return UserResponse(
        id=db_user.id,
        username=db_user.username,
        role=db_user.role,
        is_active=db_user.is_active,
        created_at=db_user.created_at,
    )


@router.post("/password")
def change_password(
    body: PasswordChangeRequest,
    user: Annotated[dict[str, Any], Depends(get_current_user)],
    state: Annotated[AppState, Depends(get_app_state)],
) -> dict[str, str]:
    """Change the current user's password."""
    try:
        result = state.user_manager.change_password(
            user["sub"], body.current_password, body.new_password
        )
    except ValueError as e:
        # The new password failed the strength rules: a client error, not a 500.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    if not result:
        # Recorded like a failed login (eDB#466): a session whose holder does
        # not know the password. With audit.log(), as it records no change.
        state.audit.log(
            event_type="auth",
            action="password_change_failed",
            user_id=user["sub"],
            username=user.get("username"),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Wrong current password",
        )
    # Sign out every existing session, including this one: whoever changes a
    # password because it leaked must also cut off anyone already holding a token.
    state.token_blacklist.revoke_all_for_user(user["sub"])
    state.log_audit(
        event_type="auth",
        action="password_changed",
        user_id=user["sub"],
        username=user.get("username"),
    )
    return {"message": "Password changed; all sessions are signed out, log in again"}


@router.post("/logout")
def logout(
    user: Annotated[dict[str, Any], Depends(get_current_user)],
    state: Annotated[AppState, Depends(get_app_state)],
    body: LogoutRequest | None = None,
) -> dict[str, str]:
    """Log out: revoke this access token and, if supplied, the refresh token."""
    _revoke(state, user)
    if body and body.refresh_token:
        refresh = state.jwt_handler.verify_token(body.refresh_token)
        if refresh and refresh.get("type") == "refresh" and refresh.get("sub") == user["sub"]:
            _revoke(state, refresh)
    state.log_audit(
        event_type="auth",
        action="logout",
        user_id=user["sub"],
        username=user.get("username"),
    )
    return {"message": "Logged out successfully"}


def _revoke(state: AppState, payload: dict[str, Any]) -> None:
    """Blacklist a verified token until it would have expired anyway.
    A token without a jti cannot be blacklisted, but get_current_user and
    /auth/refresh reject such tokens, so it has no session left to end.
    """
    keys = revocation_keys(payload)
    if keys is None:
        return
    jti, sub, _ = keys
    expires_at = datetime.fromtimestamp(payload["exp"], UTC).isoformat()
    state.token_blacklist.revoke(jti, user_id=sub, expires_at=expires_at)
