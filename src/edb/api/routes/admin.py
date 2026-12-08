"""Admin API routes for eDB."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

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
    state.audit.log(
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
    state.audit.log(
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
    # The check, the revocation and the reactivation are one transaction, and
    # BEGIN IMMEDIATE takes the write lock before the check (eDB#375). Two
    # requests for the same user used to both see it inactive; the second then
    # revoked the tokens of a login made after the first had reactivated it, and
    # answered "already active". Now the second waits for the first, up to the
    # busy timeout, and then sees the user active and revokes nothing. The
    # stores' own commit() does nothing inside the transaction, so their writes
    # are committed together by the COMMIT below.
    engine = state.database.engine
    engine.execute("BEGIN IMMEDIATE")
    try:
        target = state.user_manager.get_by_id(user_id)
        reactivated: bool | None = None
        if target is not None:
            reactivated = False
            if not target.is_active:
                state.token_blacklist.revoke_all_for_user(user_id)
                reactivated = state.user_manager.reactivate_user(user_id)
        engine.execute("COMMIT")
    except BaseException:
        # BaseException, so an interrupt does not leave the connection in the
        # transaction (eDB#267, eDB#359).
        engine.rollback()
        raise
    if reactivated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not reactivated:
        return {"message": "User is already active"}
    state.audit.log(
        event_type="admin",
        action="user_reactivated",
        user_id=user.get("sub"),
        details={"target_user": user_id},
    )
    return {"message": "User reactivated; they must log in again"}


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


@router.get("/audit/verify")
def verify_audit_chain(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.ADMIN_AUDIT))],
    last_id: int | None = None,
    head: str | None = None,
) -> dict[str, Any]:
    """Verify audit log hash chain integrity (admin only).

    The response includes the current checkpoint; passing a previously recorded
    one as last_id and head also checks that no entry up to it was deleted. When
    verification fails the checkpoint is null: one taken from a log that failed
    must never be recorded, or later checks would start trusting the tampered log.
    """
    if (last_id is None) != (head is None):
        raise HTTPException(status_code=422, detail="last_id and head must be given together")
    if last_id is not None and not 1 <= last_id <= MAX_ENTRY_ID:
        raise HTTPException(status_code=422, detail=f"last_id must be 1 to {MAX_ENTRY_ID}")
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
