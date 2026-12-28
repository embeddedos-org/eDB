"""Admin API routes for eDB."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.api.validation import PageLimit, PageOffset
from edb.auth.models import Permission, Role, UserResponse
from edb.auth.users import LastAdminError
from edb.security.audit import MAX_ENTRY_ID

router = APIRouter()


class UpdateRoleRequest(BaseModel):
    role: Role


@router.get("/users", response_model=list[UserResponse])
def list_users(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_USERS))],
) -> list[UserResponse]:
    """List all users (admin only)."""
    return state.user_manager.list_users()


@router.get("/users/{user_id}", response_model=UserResponse)
def get_user(
    user_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_USERS))],
) -> UserResponse:
    """Get one user, active or not (admin only)."""
    found = state.user_manager.get_by_id(user_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    # Without the password hash, which UserResponse has no field for.
    return UserResponse(
        id=found.id,
        username=found.username,
        role=found.role,
        is_active=found.is_active,
        created_at=found.created_at,
    )


@router.put("/users/{user_id}/role")
def update_user_role(
    user_id: str,
    request: UpdateRoleRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_ROLES))],
) -> dict[str, str]:
    """Update a user's role (admin only)."""
    # As with deactivation: an admin who could demote themselves could leave no
    # admin at all, and nobody could then manage users through the API.
    if user_id == user.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot change your own role"
        )
    try:
        success = state.user_manager.update_role(user_id, request.role)
    except LastAdminError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    state.log_audit(
        event_type="admin",
        action="role_updated",
        user_id=user.get("sub"),
        details={"target_user": user_id, "new_role": request.role.value},
    )
    return {"message": f"Role updated to {request.role.value}"}


@router.delete("/users/{user_id}")
def deactivate_user(
    user_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_USERS))],
) -> dict[str, str]:
    """Deactivate a user account (admin only)."""
    if user_id == user.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot deactivate yourself"
        )
    try:
        success = state.user_manager.deactivate_user(user_id)
    except LastAdminError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    state.log_audit(
        event_type="admin",
        action="user_deactivated",
        user_id=user.get("sub"),
        details={"target_user": user_id},
    )
    return {"message": "User deactivated"}


@router.put("/users/{user_id}/activate")
def reactivate_user(
    user_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_USERS))],
) -> dict[str, str]:
    """Reactivate a deactivated user account (admin only)."""
    # Deactivation does not revoke tokens; they stop working only because every
    # request re-reads is_active. Reactivating would bring back every unexpired
    # token issued before the deactivation, so they are revoked, and revoked
    # first: while the cutoff is being written the account is still inactive, and
    # once is_active is set the cutoff is already there. get_current_user() and
    # /auth/refresh read the account before the cutoff, so no request can see the
    # account active without the cutoff.
    #
    # A request that changes nothing (no such user, or already active) is
    # answered from a plain read, without waiting for the write lock. Otherwise
    # the revocation and the reactivation are one transaction, and BEGIN
    # IMMEDIATE takes the write lock before the user is checked again (eDB#375).
    # Two requests for the same user used to both see it inactive; the second
    # then revoked the tokens of a login made after the first had reactivated
    # it, and answered "already active". Now the second waits for the first, up
    # to the busy timeout, and then sees the user active and revokes nothing.
    # The stores' own commit() does nothing inside the transaction, so their
    # writes are committed together by the COMMIT below.
    target = state.user_manager.get_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if target.is_active:
        return {"message": "User is already active"}
    engine = state.database.engine
    if engine.conn.in_transaction:
        # Inside a caller's transaction (Database.transaction(); an HTTP
        # request never has one open) BEGIN would fail, so the caller's
        # transaction is used, as DocumentStore.update() does, and the caller
        # commits or rolls back the revocation and the reactivation together.
        found, reactivated = _revoke_and_reactivate(state, user_id)
    else:
        try:
            # Inside the try, so an interrupt just after BEGIN still rolls back.
            engine.execute("BEGIN IMMEDIATE")
            found, reactivated = _revoke_and_reactivate(state, user_id)
            engine.execute("COMMIT")
        except BaseException:
            # BaseException, so an interrupt does not leave the connection in
            # the transaction (eDB#267, eDB#359); harmless if BEGIN failed.
            engine.rollback()
            raise
    if not found:
        # Deleted by another request since the first read.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not reactivated:
        return {"message": "User is already active"}
    state.log_audit(
        event_type="admin",
        action="user_reactivated",
        user_id=user.get("sub"),
        details={"target_user": user_id},
    )
    return {"message": "User reactivated; they must log in again"}


def _revoke_and_reactivate(state: AppState, user_id: str) -> tuple[bool, bool]:
    """Check the user again, then revoke its tokens and reactivate it.

    Runs inside a transaction: from reactivate_user()'s BEGIN IMMEDIATE branch,
    which holds the write lock, or from a caller's transaction, which takes the
    lock only at its first write (a Database.transaction() savepoint is
    deferred). There, a concurrent reactivation between the check and the
    revocation fails the write with "database is locked" rather than revoking
    twice.
    Returns (found, reactivated): whether the user exists, and whether this call
    reactivated it, False if another request already had.
    """
    target = state.user_manager.get_by_id(user_id)
    if target is None:
        return False, False
    if target.is_active:
        return True, False
    state.token_blacklist.revoke_all_for_user(user_id)
    if not state.database.engine.conn.in_transaction:
        # Some SQLite errors (a full disk, an I/O error) roll back the whole
        # transaction. revoke_all_for_user() logs a failure while pruning and
        # goes on, so check that the cutoff is still part of this transaction:
        # reactivating now would commit is_active on its own, without the
        # cutoff, and bring the old tokens back.
        raise sqlite3.OperationalError(
            "the transaction was rolled back while revoking the user's tokens; "
            "the user was not reactivated"
        )
    return True, state.user_manager.reactivate_user(user_id)


@router.get("/audit")
def get_audit_logs(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_AUDIT))],
    event_type: str | None = None,
    limit: PageLimit = 100,
    offset: PageOffset = 0,
) -> dict[str, Any]:
    """Get audit log entries (admin only)."""
    logs = state.audit.get_logs(event_type=event_type, limit=limit, offset=offset)
    return {"logs": logs, "count": len(logs)}


class CheckpointQuery(BaseModel):
    """A recorded audit checkpoint, given to GET /admin/audit/verify to check.

    Both fields or neither. Checked here rather than in the route, so a bad
    value gets FastAPI's standard 422 with its list of errors, like every other
    422 from this API, instead of a string detail (eDB#350). The field range
    is checked first: a last_id out of range is reported on its own, without
    the both-or-neither error.
    """

    last_id: int | None = Field(default=None, ge=1, le=MAX_ENTRY_ID)
    head: str | None = None

    @model_validator(mode="after")
    def _both_or_neither(self) -> CheckpointQuery:
        if (self.last_id is None) != (self.head is None):
            raise ValueError("last_id and head must be given together")
        return self


@router.get("/audit/verify")
def verify_audit_chain(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_AUDIT))],
    checkpoint: Annotated[CheckpointQuery, Query()],
) -> dict[str, Any]:
    """Verify audit log hash chain integrity (admin only).

    The response includes the current checkpoint; passing a previously recorded
    one as last_id and head also checks that no entry up to it was deleted. When
    verification fails the checkpoint is null: one taken from a log that failed
    must never be recorded, or later checks would start trusting the tampered log.
    """
    last_id, head = checkpoint.last_id, checkpoint.head
    # Read before the chain is checked, then confirmed still present below, so an
    # entry deleted during the call is reported rather than returned as a head to trust.
    current = state.audit.checkpoint()
    is_valid, message = state.audit.verify_chain()
    if is_valid and last_id is not None and head is not None:
        is_valid, checkpoint_message = state.audit.verify_checkpoint(last_id, head)
        message = f"{message}; {checkpoint_message}"
    if is_valid and current is not None:
        still_present, current_message = state.audit.verify_checkpoint(**current)
        if not still_present:
            is_valid = False
            message = f"{message}; the log changed during verification: {current_message}"
    return {"valid": is_valid, "message": message, "checkpoint": current if is_valid else None}


@router.get("/stats")
def get_stats(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_USERS))],
) -> dict[str, Any]:
    """Get database statistics (admin only)."""
    return {
        "tables": state.database.sql.list_tables(),
        "collections": state.database.docs.list_collections(),
        "kv_count": state.database.kv.count(),
        "audit_entries": state.audit.count(),
        "users": len(state.user_manager.list_users()),
    }
