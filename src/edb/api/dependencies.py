"""FastAPI dependency injection for eDB."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, cast

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from edb.auth.jwt_handler import JWTHandler
from edb.auth.models import Permission, Role
from edb.auth.rbac import RBACManager
from edb.auth.token_blacklist import TokenBlacklist
from edb.auth.users import UserManager
from edb.config import EDBConfig
from edb.core.database import Database
from edb.core.schema_check import find_internal_reach
from edb.security.audit import AuditLogger
from edb.security.encryption import EncryptionManager
from edb.security.input_validation import InputValidator

logger = logging.getLogger("edb.api")
security_scheme = HTTPBearer(auto_error=False)


def revocation_keys(payload: dict[str, Any] | None) -> tuple[str, str, int] | None:
    """The ``(jti, sub, iat)`` a verified token revocation can be checked with.

    Returns None when the payload cannot be checked against the blacklist, which
    callers must treat as 401. JSON puts no type constraint on these claims, and
    the blacklist binds ``jti`` and ``sub`` as SQLite parameters and compares
    ``iat`` as an integer, so a token carrying a list, an object or a string
    there raised out of the query and reached the client as a 500 rather than a
    401. ``bool`` is rejected for ``iat`` because it is an ``int`` subclass.
    """
    if payload is None:
        return None
    jti = payload.get("jti")
    sub = payload.get("sub")
    iat = payload.get("iat", 0)
    # A token without a jti can be neither revoked by logout nor made
    # single-use; every token eDB issues now carries one.
    if not isinstance(jti, str) or not jti:
        return None
    if not isinstance(sub, str) or not sub:
        return None
    if isinstance(iat, bool) or not isinstance(iat, int):
        return None
    return jti, sub, iat


class AppState:
    """Shared application state holding all service instances."""

    def __init__(self, config: EDBConfig | None = None) -> None:
        self.config = config or EDBConfig()
        self.database = Database(self.config.db_path)
        self.jwt_handler = JWTHandler(
            secret_key=self.config.jwt_secret,
            access_token_expire_minutes=self.config.jwt_access_expire_minutes,
            refresh_token_expire_days=self.config.jwt_refresh_expire_days,
        )
        self.user_manager = UserManager(self.database.engine)
        self.token_blacklist = TokenBlacklist(self.database.engine)
        # Nothing else removes revoked tokens that have expired anyway (eDB#284).
        # Housekeeping only: if another process holds the database lock past the
        # busy timeout, start without it and try again on the next start.
        try:
            self.token_blacklist.cleanup_expired()
        except sqlite3.Error as e:
            logger.warning("Skipped removing expired revoked tokens at startup: %s", e)
        # Likewise for keys whose TTL has passed: only a read of the same key
        # deletes one otherwise.
        try:
            self.database.kv.prune_expired()
        except sqlite3.Error as e:
            logger.warning("Skipped removing expired keys at startup: %s", e)
        self.rbac = RBACManager()
        self.audit = AuditLogger(
            self.database.engine,
            key=self.config.audit_key or None,
            enabled=self.config.audit_enabled,
        )
        if not self.config.audit_enabled:
            logger.warning(
                "Audit logging is disabled (EDB_AUDIT_ENABLED=false): no audit entries are written"
            )
        if self.config.create_admin:
            self._create_admin()
        self.encryption = EncryptionManager(self.config.encryption_key)
        self.validator = InputValidator()
        # Last, once every internal table exists: a view over _edb_audit_log
        # cannot be prepared before AuditLogger creates the table, and would
        # be missed.
        self._warn_about_internal_reach()

    def _create_admin(self) -> None:
        """Create the admin EDB_CREATE_ADMIN asks for, if there is no active admin (eDB#383).

        The same rule as `edb admin create`: with an active admin already in
        the database nothing changes, so a restart neither adds a second admin
        nor resets the password, and the credentials are not needed.

        Raises:
            RuntimeError: No active admin exists, and the credentials are
                missing or weak, or the username belongs to another user (a
                non-admin, or a deactivated admin), so none could be created.
        """
        if any(u.role == Role.ADMIN and u.is_active for u in self.user_manager.list_users()):
            return
        # Only now, when an admin is to be created: a missing or weak credential
        # stops startup with the setting's name, rather than starting without
        # the admin it was asked for.
        try:
            self.config.check_admin_settings()
        except ValueError as e:
            raise RuntimeError(str(e)) from None
        username = self.config.admin_username
        try:
            created = self.user_manager.ensure_admin_exists(
                username=username,
                password=self.config.admin_password.get_secret_value(),
            )
        except ValueError as e:
            # Two workers starting together both see no admin, and the second
            # finds the username taken by the admin the first just created.
            existing = self.user_manager.get_by_username(username)
            if existing and existing.role == Role.ADMIN and existing.is_active:
                return
            raise RuntimeError(
                f"EDB_CREATE_ADMIN: no active admin exists, and none could be created: {e}"
            ) from None
        if not created:
            return
        user = self.user_manager.get_by_username(username)
        self.log_audit(
            event_type="admin",
            action="admin_created_at_startup",
            user_id=user.id if user else None,
            username=username,
            details={"source": "EDB_CREATE_ADMIN"},
        )

    def log_audit(
        self,
        event_type: str,
        action: str,
        user_id: str | None = None,
        username: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> int:
        """Write the audit entry for a change already committed; a database error is logged, not raised (eDB#367).

        A route writes its entry after its change is committed, so an entry
        that cannot be written (the database locked past the busy timeout, or
        full) must not turn the finished change into a 500, which a client
        would retry, making the change twice. The failure is logged at ERROR
        with the event type and action (not the user: no personal data in the
        application log), and the request goes on. Any other error is a bug,
        and is raised.

        Only for a committed change. An event that changes no data (a login,
        a refusal) is written with ``self.audit.log()``, so a failed write is
        an error rather than a missing security record.

        Args:
            event_type, action, user_id, username, details, ip_address: As for
                AuditLogger.log().

        Returns:
            The new entry's id, or 0 if nothing was written (logging disabled,
            or the write failed).

        Example::

            state = AppState(EDBConfig(db_path=":memory:"))
            state.log_audit(event_type="query", action="kv_set", user_id="u1")  # 1
        """
        try:
            return self.audit.log(
                event_type=event_type,
                action=action,
                user_id=user_id,
                username=username,
                details=details,
                ip_address=ip_address,
            )
        except sqlite3.Error:
            logger.error(
                "Audit entry not written for a committed change (event_type=%r, action=%r)",
                event_type,
                action,
                exc_info=True,
            )
            return 0

    def _warn_about_internal_reach(self) -> None:
        """Log each view and trigger that reaches eDB's internal tables (eDB#334).

        Report only: the API still starts. POST /sql/execute refuses to create
        such objects (eDB#328), so these were made another way.
        """
        try:
            found = find_internal_reach(self.database.engine.conn)
        except sqlite3.Error as e:
            logger.warning("Could not check views and triggers at startup: %s", e)
            return
        for item in found:
            if item.unchecked is not None:
                logger.warning(
                    "The %s %r could not be checked for reaching eDB's internal tables (%r); "
                    "run `edb check`",
                    item.kind,
                    item.name,
                    item.unchecked,
                )
                continue
            logger.warning(
                "The %s %r reaches eDB's internal tables (%s); run `edb check` and drop it "
                "unless it was created on purpose",
                item.kind,
                item.name,
                # repr(), so a crafted name cannot forge a log line.
                ", ".join(repr(table) for table in item.tables),
            )


def get_app_state(request: Request) -> AppState:
    """Get the shared AppState from the request."""
    return cast(AppState, request.app.state.edb)


def get_database(state: Annotated[AppState, Depends(get_app_state)]) -> Database:
    return state.database


def get_jwt_handler(state: Annotated[AppState, Depends(get_app_state)]) -> JWTHandler:
    return state.jwt_handler


def get_user_manager(state: Annotated[AppState, Depends(get_app_state)]) -> UserManager:
    return state.user_manager


def get_audit(state: Annotated[AppState, Depends(get_app_state)]) -> AuditLogger:
    return state.audit


async def get_current_user(
    state: Annotated[AppState, Depends(get_app_state)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security_scheme)] = None,
) -> dict[str, Any]:
    """Extract and verify the current user from JWT token."""
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = state.jwt_handler.verify_token(credentials.credentials)
    keys = revocation_keys(payload)
    if payload is None or keys is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )
    # The token is signed proof of who logged in, not of what they may do now:
    # an admin can deactivate or re-role a user while their token is still
    # valid, so the account is re-read on every request.
    db_user = state.user_manager.get_by_id(payload.get("sub", ""))
    if db_user is None or not db_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # Revocation is checked after the account, not before: reactivation writes
    # the revocation cutoff before it sets is_active again (eDB#272), so a request
    # that has seen the account active is sure to see the cutoff too.
    if state.token_blacklist.is_revoked(keys[0]) or state.token_blacklist.is_revoked_for_user(
        keys[1], keys[2]
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload["role"] = db_user.role.value

    return payload


def require_permission(
    permission: Permission,
) -> Callable[
    [AppState, dict[str, Any]],
    Coroutine[Any, Any, dict[str, Any]],
]:
    """Create a dependency that checks for a specific permission."""

    async def check(
        state: Annotated[AppState, Depends(get_app_state)],
        user: Annotated[dict[str, Any], Depends(get_current_user)],
    ) -> dict[str, Any]:
        role = user.get("role", "")
        if not state.rbac.has_permission(role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission.value}",
            )
        return user

    return check


def require_admin() -> Callable:
    """Dependency that requires admin role."""
    return require_permission(Permission.ADMIN_USERS)
