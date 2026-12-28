"""User management for eDB."""

from __future__ import annotations

import functools
import logging
import re
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

import bcrypt

from edb.auth.models import Role, User, UserCreate, UserResponse
from edb.core.engine import StorageEngine

USERS_TABLE = "_edb_users"
logger = logging.getLogger("edb.auth.users")

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72  # bcrypt cannot hash a longer password
PASSWORD_POLICY = (
    "Password must be at least 12 characters and contain uppercase, "
    "lowercase, digit, and special character."
)


def validate_password_strength(password: str) -> None:
    """Enforce password complexity requirements."""
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password too long — must be at most {MAX_PASSWORD_BYTES} bytes")
    errors: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"at least {MIN_PASSWORD_LENGTH} characters")
    if not re.search(r"[A-Z]", password):
        errors.append("an uppercase letter")
    if not re.search(r"[a-z]", password):
        errors.append("a lowercase letter")
    if not re.search(r"\d", password):
        errors.append("a digit")
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>\-_=+\[\]\\;'/`~]", password):
        errors.append("a special character")
    if errors:
        raise ValueError(f"Password too weak — must contain: {', '.join(errors)}")


@functools.cache
def _unmatchable_password_hash() -> str:
    """bcrypt hash of a random secret, so a failed lookup costs as much as a wrong password."""
    return bcrypt.hashpw(secrets.token_bytes(32), bcrypt.gensalt()).decode("utf-8")


class LastAdminError(Exception):
    """Raised when a role change or deactivation would leave no active admin."""


# Appended to the WHERE clause of a write that can take away a user's admin
# rights: the row is left alone if it is the last active admin. Decided inside
# the UPDATE itself, which holds SQLite's write lock while the subquery counts,
# so two admins demoting each other at the same moment cannot both succeed
# (the routes' "not yourself" checks run before the write and cannot see that).
_KEEPS_AN_ACTIVE_ADMIN = (
    " AND (role <> ? OR is_active = 0"
    f' OR (SELECT COUNT(*) FROM "{USERS_TABLE}" WHERE role = ? AND is_active = 1) > 1)'
)

# The complete statements, fixed at import time: only constants go into the SQL
# text, and every value is bound through "?".
_SET_ROLE = f'UPDATE "{USERS_TABLE}" SET role = ?, updated_at = ? WHERE id = ?'
_SET_ROLE_KEEPING_AN_ADMIN = _SET_ROLE + _KEEPS_AN_ACTIVE_ADMIN
_DEACTIVATE_KEEPING_AN_ADMIN = (
    f'UPDATE "{USERS_TABLE}" SET is_active = 0, updated_at = ? WHERE id = ?'
    + _KEEPS_AN_ACTIVE_ADMIN
)


class UserManager:
    """Manages eDB users: creation, authentication, password hashing."""

    def __init__(self, engine: StorageEngine) -> None:
        self._engine = engine
        self._ensure_table()

    def _ensure_table(self) -> None:
        self._engine.execute(f"""
            CREATE TABLE IF NOT EXISTS "{USERS_TABLE}" (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'read_only',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        self._engine.commit()

    def create_user(self, user_data: UserCreate, skip_password_check: bool = False) -> UserResponse:
        """Create a new user with hashed password.

        Raises ValueError if the username is taken, including when another call
        takes it while this one hashes the password (eDB#311). That holds for a
        call made outside Database.transaction(): inside one, SQLite refuses the
        second writer with sqlite3.OperationalError ("database is locked") before
        the UNIQUE constraint is reached.
        """
        if self.get_by_username(user_data.username):
            raise ValueError(f"Username '{user_data.username}' already exists")

        if not skip_password_check:
            validate_password_strength(user_data.password)

        user_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        password_hash = self._hash_password(user_data.password)

        try:
            self._engine.execute(
                f"""INSERT INTO "{USERS_TABLE}"
                (id, username, password_hash, role, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)""",
                (user_id, user_data.username, password_hash, user_data.role.value, now, now),
            )
        except sqlite3.IntegrityError as e:
            # The check above runs before bcrypt, which takes a while, so another
            # request can create the same username in between; the UNIQUE
            # constraint then refuses this INSERT (eDB#311). Same error as the
            # check, so the route answers 409 either way. Any other constraint
            # failure keeps its own error.
            if self.get_by_username(user_data.username) is not None:
                # %r: the username is anonymous input and may hold a newline,
                # which %s would write as a second, forged log line.
                logger.info(
                    "Username %r was taken between the check and the insert (eDB#311).",
                    user_data.username,
                )
                raise ValueError(f"Username '{user_data.username}' already exists") from e
            raise
        self._engine.commit()

        return UserResponse(
            id=user_id,
            username=user_data.username,
            role=user_data.role,
            is_active=True,
            created_at=datetime.fromisoformat(now),
        )

    def authenticate(self, username: str, password: str) -> User | None:
        """Authenticate a user by username and password."""
        user = self.get_by_username(username)
        # Run bcrypt even when the account is missing or inactive: returning early
        # would make those logins measurably faster and reveal which usernames exist.
        password_hash = user.password_hash if user else _unmatchable_password_hash()
        if not self._verify_password(password, password_hash):
            return None
        if user is None or not user.is_active:
            return None
        return user

    def get_by_id(self, user_id: str) -> User | None:
        """Get a user by ID."""
        row = self._engine.fetchone(
            f'SELECT * FROM "{USERS_TABLE}" WHERE id = ?', (user_id,)
        )
        return self._row_to_user(row) if row else None

    def get_by_username(self, username: str) -> User | None:
        """Get a user by username."""
        row = self._engine.fetchone(
            f'SELECT * FROM "{USERS_TABLE}" WHERE username = ?', (username,)
        )
        return self._row_to_user(row) if row else None

    def count(self) -> int:
        """Return how many users there are, deactivated ones included."""
        row = self._engine.fetchone(f'SELECT COUNT(*) AS n FROM "{USERS_TABLE}"')
        return int(row["n"]) if row is not None else 0

    def list_users(self) -> list[UserResponse]:
        """List all users (without passwords)."""
        rows = self._engine.fetchall(f'SELECT * FROM "{USERS_TABLE}" ORDER BY created_at')
        return [
            UserResponse(
                id=row["id"],
                username=row["username"],
                role=Role(row["role"]),
                is_active=bool(row["is_active"]),
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def update_role(self, user_id: str, role: Role) -> bool:
        """Update a user's role.

        Returns False if the user does not exist. Raises LastAdminError if the
        user is the last active admin and `role` is not admin.
        """
        now = datetime.now(UTC).isoformat()
        # Sourcery's raw-query rule flags any execute() whose SQL is not a literal.
        # These statements are module constants built only from constants, and every
        # value is bound through "?", so the rule is suppressed on these calls.
        if role is Role.ADMIN:
            cursor = self._engine.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                _SET_ROLE, (role.value, now, user_id)
            )
        else:
            cursor = self._engine.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                _SET_ROLE_KEEPING_AN_ADMIN,
                (role.value, now, user_id, Role.ADMIN.value, Role.ADMIN.value),
            )
        self._engine.commit()
        return self._updated_or_refused(cursor.rowcount, user_id)

    def deactivate_user(self, user_id: str) -> bool:
        """Deactivate a user account.

        Returns False if the user does not exist. Raises LastAdminError if the
        user is the last active admin.
        """
        now = datetime.now(UTC).isoformat()
        # A module constant statement, every value bound through "?": see update_role().
        cursor = self._engine.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
            _DEACTIVATE_KEEPING_AN_ADMIN, (now, user_id, Role.ADMIN.value, Role.ADMIN.value)
        )
        self._engine.commit()
        return self._updated_or_refused(cursor.rowcount, user_id)

    def reactivate_user(self, user_id: str) -> bool:
        """Reactivate a deactivated user account.

        Returns True if the user was inactive and is now active, False if there is
        no such user or the user was already active.
        """
        now = datetime.now(UTC).isoformat()
        cursor = self._engine.execute(
            f'UPDATE "{USERS_TABLE}" SET is_active = 1, updated_at = ? '
            "WHERE id = ? AND is_active = 0",
            (now, user_id),
        )
        self._engine.commit()
        return bool(cursor.rowcount > 0)

    def _updated_or_refused(self, rowcount: int, user_id: str) -> bool:
        """Turn an UPDATE's row count into the result: no row means either no such
        user (False) or the last-admin condition left it alone (LastAdminError)."""
        if rowcount > 0:
            return True
        if self.get_by_id(user_id) is None:
            return False
        raise LastAdminError("Cannot remove the last active admin")

    def ensure_admin_exists(self, username: str, password: str) -> bool:
        """Create an admin user with the provided credentials if no active admin exists.

        Returns True if the admin was created, False if an active admin already existed.
        A deactivated admin does not count: it cannot log in, so with only such admins
        left this is the way back to an admin (`edb admin create`).

        Callers in other processes are serialised by SQLite's write lock, so only
        one of them creates the admin (eDB#401). Inside a caller's transaction the
        lock is the caller's: call it after the transaction's first write, or
        after BEGIN IMMEDIATE, or a concurrent caller can fail with "database is
        locked" instead of waiting.
        """
        validate_password_strength(password)
        # Without the lock first: an admin usually exists, and then no write
        # lock is needed.
        if self._active_admin_exists():
            logger.info("Admin user already exists, skipping creation.")
            return False
        # The check and the insert must not interleave with another process's
        # (two `edb admin create` runs at once), or each sees no admin and each
        # creates one (eDB#401). The write lock is taken before the check is repeated, so a
        # second writer waits, up to the busy timeout, and then finds this
        # admin. It is held while create_user() hashes the password, which
        # happens once, for the first admin. Inside a caller's transaction BEGIN
        # would fail, so the caller's transaction is used, and the caller
        # commits the admin.
        engine = self._engine
        if engine.conn.in_transaction:
            created = self._create_first_admin(username, password)
        else:
            try:
                # Inside the try, so an interrupt just after BEGIN still rolls back.
                engine.execute("BEGIN IMMEDIATE")
                created = self._create_first_admin(username, password)
                # Raw COMMIT, not engine.commit(): that returns early inside an
                # explicit transaction, so it would commit nothing.
                engine.execute("COMMIT")
            except BaseException:
                # BaseException, so an interrupt does not leave the connection in
                # the transaction (eDB#267, eDB#359). A failed ROLLBACK must not
                # replace the error being raised, so it is logged instead:
                # rollback() has then discarded the connection, so nothing is
                # left in the transaction.
                try:
                    engine.rollback()
                except sqlite3.Error as rollback_error:
                    logger.error("Could not roll back a failed admin creation: %s", rollback_error)
                raise
        if created:
            logger.info("Admin user '%s' created.", username)
        else:
            logger.info("Admin user already exists, skipping creation.")
        return created

    def _active_admin_exists(self) -> bool:
        row = self._engine.fetchone(
            f'SELECT id FROM "{USERS_TABLE}" WHERE role = ? AND is_active = 1',
            (Role.ADMIN.value,),
        )
        return row is not None

    def _create_first_admin(self, username: str, password: str) -> bool:
        """Create the admin unless one is active; the caller holds the write lock."""
        if self._active_admin_exists():
            return False
        self.create_user(
            UserCreate(username=username, password=password, role=Role.ADMIN),
            skip_password_check=True,
        )
        return True

    def change_password(self, user_id: str, current_password: str, new_password: str) -> bool:
        """Change a user password after verifying the current one.

        Returns False if the user does not exist, the current password is wrong,
        or another change replaced the password after it was verified here: two
        changes with the same current password no longer both succeed (eDB#403).
        """
        user = self.get_by_id(user_id)
        if user is None:
            return False
        if not self._verify_password(current_password, user.password_hash):
            return False
        validate_password_strength(new_password)
        new_hash = self._hash_password(new_password)
        verified_hash = user.password_hash
        # A few attempts at most: each one that loses needs yet another change,
        # every one of them to the same password, to land in between.
        for _attempt in range(3):
            # Only over the hash that was verified. bcrypt takes long enough for
            # another change to verify the same current password and write first;
            # an unconditional UPDATE then overwrote that change and still
            # reported success, and the last write chose the password.
            cursor = self._engine.execute(
                f'UPDATE "{USERS_TABLE}" SET password_hash = ?, updated_at = ? '
                "WHERE id = ? AND password_hash = ?",
                (new_hash, datetime.now(UTC).isoformat(), user_id, verified_hash),
            )
            self._engine.commit()
            if cursor.rowcount > 0:
                return True
            # Another change wrote first. If it set the same password again, the
            # hash differs (bcrypt salts each one) but the password given is
            # still current, so the change goes ahead over the new hash.
            user = self.get_by_id(user_id)
            if user is None or not self._verify_password(current_password, user.password_hash):
                return False
            verified_hash = user.password_hash
        return False

    def _hash_password(self, password: str) -> str:
        salt = bcrypt.gensalt()
        return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")

    def _verify_password(self, password: str, password_hash: str) -> bool:
        # bcrypt refuses passwords over 72 bytes with ValueError. No stored password
        # can be that long, so it is simply a wrong password, not a server error.
        try:
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        except ValueError:
            return False

    def _row_to_user(self, row: Any) -> User:
        return User(
            id=row["id"],
            username=row["username"],
            password_hash=row["password_hash"],
            role=Role(row["role"]),
            is_active=bool(row["is_active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
