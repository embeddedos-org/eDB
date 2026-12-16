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

        The user's other markers are then deleted, all but the newest (eDB#337):
        only the newest is ever read, and it revokes every token an older one
        did, so deleting those can never make a revoked token valid again. A
        user keeps one marker however often their tokens are revoked. The new
        marker is committed first, so the user is never without one, and a
        failure while pruning (the database locked past the busy timeout) is
        logged rather than raised: the revocation has taken effect, and the
        next start's cleanup_expired() removes what was left. Inside a caller's
        transaction (as PUT /admin/users/{id}/activate runs it, eDB#375) the
        marker is committed with that transaction instead, so a caller that
        rolls back discards the revocation too.
        """
        now = datetime.now(UTC).isoformat()
        cursor = self._engine.execute(
            f"""INSERT OR IGNORE INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at)
            VALUES (?, ?, ?)""",
            (f"user_revoke_{user_id}_{now}", user_id, now),
        )
        self._engine.commit()
        try:
            self._prune_markers(user_id)
        except sqlite3.Error as e:
            logger.warning("Could not prune older revocation markers; the next start will: %s", e)
        return int(cursor.rowcount)

    def _prune_markers(self, user_id: str | None = None) -> int:
        """Delete every cutoff marker but each user's newest; return how many.

        By ``revoked_at``, not by when this runs, so markers written out of
        order or under a clock that moved back still leave exactly the one
        is_revoked_for_user() reads. With ``user_id``, only that user's.

        One pass that keeps the rows SQLite picks as each user's newest: with a
        single MAX() aggregate, the bare ``rowid`` comes from the row holding
        the maximum. A correlated MAX() per row was quadratic when the
        (user_id, revoked_at) index is missing, which is exactly the case of an
        old database opened while an older process holds the lock. In one run
        (CPython 3.11.7, SQLite 3.41.2, arm64 macOS, in-memory, index absent),
        20,000 markers took 26.6 s with that query and 0.014 s with this one,
        and 100,000 took 0.088 s: linear in the number of markers. A marker
        without a user_id is never kept by the unscoped prune that
        cleanup_expired() runs, since is_revoked_for_user() cannot read it; a
        prune scoped to one user_id leaves such markers alone.
        If two markers share the newest revoked_at, one is kept; both carry
        the same cutoff, so no token's status changes.
        """
        only_user = "AND user_id = ?" if user_id is not None else ""
        cursor = self._engine.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
            f"""DELETE FROM "{BLACKLIST_TABLE}"
            WHERE token_jti GLOB 'user_revoke_*' {only_user}
            AND rowid NOT IN (
                SELECT rowid FROM (
                    SELECT rowid, MAX(revoked_at) FROM "{BLACKLIST_TABLE}"
                    WHERE token_jti GLOB 'user_revoke_*' AND user_id IS NOT NULL {only_user}
                    GROUP BY user_id
                )
            )""",
            (user_id, user_id) if user_id is not None else (),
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
        """Remove expired entries, and cutoff markers a newer one supersedes.

        A revoked token's row goes once its ``expires_at`` has passed. A cutoff
        marker has no expiry, but only each user's newest is read, so any older
        marker of the same user goes too (eDB#337); revoke_all_for_user() keeps
        it that way, and this cleans up databases written before it did.
        Returns the number of rows removed.
        """
        now = datetime.now(UTC).isoformat()
        cursor = self._engine.execute(
            f'DELETE FROM "{BLACKLIST_TABLE}" WHERE expires_at IS NOT NULL AND expires_at < ?',
            (now,),
        )
        self._engine.commit()
        return int(cursor.rowcount) + self._prune_markers()
