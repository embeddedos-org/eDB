"""Token blacklist for JWT revocation.

Stores revoked tokens to support logout and token invalidation.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime

from edb.core.engine import StorageEngine

BLACKLIST_TABLE = "_edb_token_blacklist"
logger = logging.getLogger("edb.auth.token_blacklist")


class TokenBlacklist:
    """Manages revoked JWT tokens."""

    def __init__(self, engine: StorageEngine) -> None:
        self._engine = engine
        self._ensure_table()

    def _ensure_table(self) -> None:
        self._engine.execute(f"""
            CREATE TABLE IF NOT EXISTS "{BLACKLIST_TABLE}" (
                token_jti TEXT PRIMARY KEY,
                user_id TEXT,
                revoked_at TEXT NOT NULL,
                expires_at TEXT
            )
        """)
        # is_revoked_for_user() runs on every authenticated request and filters on
        # user_id; without this index it read every revocation marker of every
        # user (about 23 ms per request with 100,000 markers), with it one user's
        # (eDB#284). Partial, so it holds only the cutoff markers: a user's own
        # revoked tokens (one per logout or refresh) are not in it and cannot slow
        # the lookup (about 19 ms with 100,000 of them in a full index). Created on
        # the next open of an existing database. Creating it takes the write lock,
        # so if another process (an older version still running during an upgrade)
        # holds that past the busy timeout, the app starts without it: the lookup
        # is slower but gives the same answer, and the next start creates it.
        try:
            self._engine.execute(
                f'CREATE INDEX IF NOT EXISTS "idx{BLACKLIST_TABLE}_user" '
                f'ON "{BLACKLIST_TABLE}" (user_id, revoked_at) '
                "WHERE token_jti GLOB 'user_revoke_*'"
            )
        except sqlite3.Error as e:
            logger.warning(
                "Could not create the revocation index; trying again on the next start: %s", e
            )
        self._engine.commit()

    def revoke(
        self, token_jti: str, user_id: str | None = None, expires_at: str | None = None
    ) -> None:
        """Add a token to the blacklist."""
        now = datetime.now(UTC).isoformat()
        self._engine.execute(
            f"""INSERT OR IGNORE INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at, expires_at)
            VALUES (?, ?, ?, ?)""",
            (token_jti, user_id, now, expires_at),
        )
        self._engine.commit()
        logger.info("Token revoked: %s", token_jti[:16])

    def is_revoked(self, token_jti: str) -> bool:
        """Check if a token has been revoked."""
        row = self._engine.fetchone(
            f'SELECT token_jti FROM "{BLACKLIST_TABLE}" WHERE token_jti = ?',
            (token_jti,),
        )
        return row is not None

    def revoke_all_for_user(self, user_id: str) -> int:
        """Revoke every token issued to ``user_id`` up to now.

        Records a cutoff marker rather than listing tokens: ``is_revoked_for_user()``
        then rejects any token issued before it. Returns 1 if the marker was
        written (0 only if an identical marker already existed).
        """
        now = datetime.now(UTC).isoformat()
        cursor = self._engine.execute(
            f"""INSERT OR IGNORE INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at)
            VALUES (?, ?, ?)""",
            (f"user_revoke_{user_id}_{now}", user_id, now),
        )
        self._engine.commit()
        return int(cursor.rowcount)

    def is_revoked_for_user(self, user_id: str, issued_at: int) -> bool:
        """Check if a token predates the user's latest ``revoke_all_for_user()`` call.

        ``user_id`` is the token's ``sub`` and ``issued_at`` its ``iat`` (Unix time,
        whole seconds). Returns True if the token was issued in an earlier second
        than the latest cutoff for that user, False if it was issued in the same
        second or later, or if the user has no cutoff.
        """
        row = self._engine.fetchone(
            f"""SELECT MAX(revoked_at) AS cutoff FROM "{BLACKLIST_TABLE}"
            WHERE user_id = ? AND token_jti GLOB 'user_revoke_*'""",
            (user_id,),
        )
        if row is None or row["cutoff"] is None:
            return False
        # iat has whole-second precision, so a token issued in the same second as
        # the cutoff is kept: a login straight after a password change must work.
        # The cost is that a token issued earlier in that same second also stays
        # valid for the rest of its lifetime.
        return issued_at < int(datetime.fromisoformat(row["cutoff"]).timestamp())

    def cleanup_expired(self) -> int:
        """Remove expired entries from the blacklist."""
        now = datetime.now(UTC).isoformat()
        cursor = self._engine.execute(
            f'DELETE FROM "{BLACKLIST_TABLE}" WHERE expires_at IS NOT NULL AND expires_at < ?',
            (now,),
        )
        self._engine.commit()
        return int(cursor.rowcount)
