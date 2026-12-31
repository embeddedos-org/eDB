"""Tamper-resistant audit logging for eDB.

Records all queries, auth events, and admin actions with hash-chain
verification to detect tampering.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import sqlite3
import threading
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

from edb.core.engine import StorageEngine
from edb.core.paging import MAX_SQLITE_INT, check_page_arg

logger = logging.getLogger("edb.security.audit")

AUDIT_TABLE = "_edb_audit_log"
# The largest id SQLite can store; a larger last_id would make it raise OverflowError.
MAX_ENTRY_ID = MAX_SQLITE_INT

# How entry_hash is computed; stored per entry so older logs still verify.
# 1: "|"-joined text without username and ip_address (logs written before 2).
# 2: SHA-256 of a JSON array of every stored field, so none can be changed
#    unnoticed. Anyone who can write the database can still recompute it.
# 3: HMAC-SHA256 of the same array with the audit key (EDB_AUDIT_KEY), so a
#    changed entry cannot be given a valid hash without the key (#236).
# Version 1 and 2 entries carry no secret, so after a version 3 entry they are
# rejected: otherwise relabelling a keyed entry as unkeyed would skip the key.
# With a key configured, a log whose entries are all unkeyed is rejected, and a
# logger given a key writes one keyed "audit_key_enabled" entry when the newest
# entry is unkeyed. The key protects the entries that are kept: removing every
# keyed entry and rewriting the rest as version 2 looks, after the next start, like
# a key enabled on an older log. Like deleting the newest entries, that is only
# detected against a checkpoint recorded outside the database (#236).
HASH_VERSION = 2
KEYED_HASH_VERSION = 3
_HASHED_FIELDS = (
    "timestamp",
    "event_type",
    "user_id",
    "username",
    "action",
    "details",
    "ip_address",
)

class AuditLogger:
    """Append-only audit log with hash chain verification."""

    def __init__(self, engine: StorageEngine, key: str | None = None, enabled: bool = True) -> None:
        """Open the audit log on ``engine``, creating its table if needed.

        Args:
            engine: The storage engine holding the audit table.
            key: The secret for keyed entry hashes (EDB_AUDIT_KEY), or None.
            enabled: False makes log() write nothing (EDB_AUDIT_ENABLED,
                eDB#383); reading and verifying the entries already stored
                work either way. Must be a bool.

        Raises:
            TypeError: if ``enabled`` is not a bool.

        Example::

            audit = AuditLogger(StorageEngine(":memory:"))
            audit.log(event_type="auth", action="login", user_id="u1")  # 1
            AuditLogger(StorageEngine(":memory:"), enabled=False).log(
                event_type="auth", action="login"
            )  # 0
        """
        if not isinstance(enabled, bool):
            # A string such as "false" is truthy, so it would leave auditing on.
            raise TypeError(f"enabled must be a bool, not {type(enabled).__name__}")
        self._engine = engine
        self._enabled = enabled
        # With a key, new entries are written as version 3 (keyed); without one
        # as version 2, and a log holding version 3 entries cannot be verified.
        self._key = key.encode("utf-8") if key else None
        self._version = KEYED_HASH_VERSION if self._key else HASH_VERSION
        # FastAPI runs sync routes in a thread pool, so two requests can log at
        # once. Reading the last hash and inserting the next entry must not
        # interleave, or both entries chain to the same predecessor and
        # verify_chain() reports the log as tampered.
        self._lock = threading.Lock()
        self._ensure_table()
        if self._key is not None and not self._newest_entry_is_keyed():
            self.log(event_type="audit", action="audit_key_enabled")

    def _ensure_table(self) -> None:
        self._engine.execute(f"""
            CREATE TABLE IF NOT EXISTS "{AUDIT_TABLE}" (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                user_id TEXT,
                username TEXT,
                action TEXT NOT NULL,
                details TEXT,
                ip_address TEXT,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL,
                hash_version INTEGER NOT NULL DEFAULT 1
            )
        """)
        columns = {
            row["name"] for row in self._engine.fetchall(f'PRAGMA table_info("{AUDIT_TABLE}")')
        }
        if "hash_version" not in columns:
            # A log created before hash_version existed: its entries are version 1.
            try:
                self._engine.execute(
                    f'ALTER TABLE "{AUDIT_TABLE}" ADD COLUMN hash_version INTEGER NOT NULL DEFAULT 1'
                )
            except sqlite3.OperationalError as e:
                # Another process opening the same log added it in the meantime.
                if "duplicate column name" not in str(e):
                    raise
        self._engine.commit()

    def log(
        self,
        event_type: str,
        action: str,
        user_id: str | None = None,
        username: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> int:
        """Log an audit event.

        Args:
            event_type: The kind of event, such as "auth", "admin" or "security".
            action: What happened, such as "login" or "user_deactivated".
            user_id: The acting user's id, if any.
            username: The acting user's name, if any.
            details: Extra JSON-serializable detail, stored as JSON text.
            ip_address: The client's address, if known.

        Returns:
            The new entry's id, or 0 when logging is disabled (nothing is written).

        Writers in other processes are serialised by SQLite's write lock, so each
        entry chains to the one before it (eDB#399). Inside a caller's
        transaction the lock is the caller's: call this after the transaction's
        first write, or after BEGIN IMMEDIATE, or a concurrent writer can make
        this one fail with "database is locked" instead of waiting.
        """
        if not self._enabled:
            return 0
        details_json = json.dumps(details) if details else None
        with self._lock:
            # The thread lock covers this process only. Another process writing
            # to the same database (uvicorn --workers N, or an edb command) could
            # read the same newest hash, and both entries would chain to it, so
            # the write lock is taken before the hash is read: a second writer
            # waits, up to the busy timeout, and then reads this entry (eDB#399).
            # Inside a caller's transaction BEGIN would fail, so the entry is
            # written in that transaction, as before, and the caller commits it.
            engine = self._engine
            if engine.conn.in_transaction:
                # By name: user_id and username are both str | None, and swapped
                # they would misattribute the entry without any error.
                return self._append(
                    event_type=event_type,
                    action=action,
                    user_id=user_id,
                    username=username,
                    details_json=details_json,
                    ip_address=ip_address,
                )
            try:
                # Inside the try, so an interrupt just after BEGIN still rolls back.
                engine.execute("BEGIN IMMEDIATE")
                entry_id = self._append(
                    event_type=event_type,
                    action=action,
                    user_id=user_id,
                    username=username,
                    details_json=details_json,
                    ip_address=ip_address,
                )
                # Raw COMMIT, not engine.commit(): that returns early inside an
                # explicit transaction, so it would commit nothing.
                engine.execute("COMMIT")
            except BaseException:
                # BaseException, so an interrupt does not leave the connection in
                # the transaction (eDB#267, eDB#359); harmless if BEGIN failed.
                # A failed ROLLBACK must not replace the error being raised, so
                # it is logged instead: rollback() has then discarded the
                # connection, so nothing is left in the transaction.
                try:
                    engine.rollback()
                except sqlite3.Error as rollback_error:
                    logger.error("Could not roll back a failed audit write: %s", rollback_error)
                raise
            return entry_id

    def _append(
        self,
        event_type: str,
        action: str,
        user_id: str | None,
        username: str | None,
        details_json: str | None,
        ip_address: str | None,
    ) -> int:
        """Insert one entry chained to the newest; the caller holds the locks."""
        timestamp = datetime.now(UTC).isoformat()
        prev_hash = self._get_last_hash()
        entry = {
            "timestamp": timestamp,
            "event_type": event_type,
            "user_id": user_id,
            "username": username,
            "action": action,
            "details": details_json,
            "ip_address": ip_address,
        }
        entry_hash = self._hash(entry, prev_hash, self._version)

        cursor = self._engine.execute(
            f"""INSERT INTO "{AUDIT_TABLE}"
            (timestamp, event_type, user_id, username, action,
             details, ip_address, prev_hash, entry_hash, hash_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                timestamp,
                event_type,
                user_id,
                username,
                action,
                details_json,
                ip_address,
                prev_hash,
                entry_hash,
                self._version,
            ),
        )
        return cursor.lastrowid or 0

    def get_logs(
        self,
        event_type: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Retrieve audit log entries with optional filtering."""
        # Checked here, not only by GET /admin/audit (eDB#217): SQLite reads a
        # negative LIMIT as "no limit", ignores a negative OFFSET, and cannot bind
        # a value past its 64-bit range.
        check_page_arg("limit", limit, 1)
        check_page_arg("offset", offset)
        sql = f'SELECT * FROM "{AUDIT_TABLE}"'
        params: list[Any] = []
        conditions = []

        if event_type:
            conditions.append("event_type = ?")
            params.append(event_type)
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)

        if conditions:
            sql += " WHERE " + " AND ".join(conditions)

        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = self._engine.fetchall(sql, tuple(params))
        return [self._row_to_dict(row) for row in rows]

    def checkpoint(self) -> dict[str, Any] | None:
        """Return the newest entry's id and hash, or None for an empty log.

        verify_chain() checks the chain only as far as it goes, so deleting the
        newest entries leaves a valid, shorter chain (#236). Recorded outside the
        database, a checkpoint lets verify_checkpoint() detect that later.
        """
        row = self._engine.fetchone(
            f'SELECT id, entry_hash FROM "{AUDIT_TABLE}" ORDER BY id DESC LIMIT 1'
        )
        if row is None:
            return None
        head = row["entry_hash"]
        if isinstance(head, bytes):
            # log() always stores text; a BLOB here was written by someone else.
            # verify_chain() reports it, and as hex it can still be returned.
            head = head.hex()
        return {"last_id": row["id"], "head": head}

    def verify_checkpoint(self, last_id: int, head: str) -> tuple[bool, str]:
        """Check that the entry a checkpoint recorded is still in the log, unchanged.

        With verify_chain() passing, this shows no entry up to the checkpoint was
        deleted. Entries written after it are covered only by a newer checkpoint.
        """
        if not 1 <= last_id <= MAX_ENTRY_ID:
            return False, f"Checkpoint entry {last_id} is not a valid entry id"
        row = self._engine.fetchone(
            f'SELECT entry_hash FROM "{AUDIT_TABLE}" WHERE id = ?', (last_id,)
        )
        if row is None:
            # sqlite_sequence keeps the highest id the table has used, so a missing
            # id at or below it was deleted. An id above it may be from a different
            # log, but anyone who can write the database (POST /sql/execute included)
            # can truncate the log and roll sqlite_sequence back, so that case names
            # both causes instead of reporting the harmless one.
            seq = self._engine.fetchone(
                "SELECT seq FROM sqlite_sequence WHERE name = ?", (AUDIT_TABLE,)
            )
            if seq is None or last_id > seq["seq"]:
                return False, (
                    f"Checkpoint entry {last_id} is not in this log: entries were deleted, "
                    "or the checkpoint is from a different log"
                )
            return False, f"Checkpoint entry {last_id} is missing: entries were deleted"
        # Constant time, as in verify_chain(): with an audit key the hash is an HMAC.
        if not self._hash_matches(row["entry_hash"], head):
            return False, f"Checkpoint entry {last_id} has a different hash: it was replaced"
        return True, f"Checkpoint entry {last_id} is present and unchanged"

    def verify_chain(self) -> tuple[bool, str]:
        """Verify the integrity of the audit log hash chain.

        Returns (is_valid, message).

        With a key configured, the log must hold a keyed entry, since a logger
        given a key writes one; a log without one was emptied or rewritten. A
        disabled logger (EDB_AUDIT_ENABLED=false) writes none, so then that
        requirement does not apply (eDB#383); every entry's hash and chain
        link are still checked.
        """
        # Row by row: the log only grows, and each entry is checked against the one
        # before it alone. One statement, so the whole check still sees one state
        # of the log. Closed on an early return too, so it holds no read open.
        with closing(
            self._engine.execute(f'SELECT * FROM "{AUDIT_TABLE}" ORDER BY id ASC')
        ) as rows:
            return self._verify_rows(rows)

    def _verify_rows(self, rows: Iterable[Any]) -> tuple[bool, str]:
        count = 0
        prev_hash = "genesis"
        keyed_seen = False
        for row in rows:
            count += 1
            version = row["hash_version"]
            if version not in (1, HASH_VERSION, KEYED_HASH_VERSION) or (
                keyed_seen and version != KEYED_HASH_VERSION
            ):
                return False, f"Tampered entry detected at ID {row['id']}: hash_version {version}"
            if version == KEYED_HASH_VERSION:
                if self._key is None:
                    return False, (
                        f"Cannot verify entry {row['id']}: it is keyed (hash_version 3) "
                        "and no audit key is configured"
                    )
                keyed_seen = True
            if row["prev_hash"] != prev_hash:
                return False, f"Chain broken at entry {row['id']}: prev_hash mismatch"
            if not self._hash_matches(row["entry_hash"], self._hash(row, prev_hash, version)):
                return False, f"Tampered entry detected at ID {row['id']}"

            prev_hash = row["entry_hash"]

        if count == 0:
            if self._key is not None and self._enabled:
                # A logger given a key always writes a keyed entry, so with a key
                # configured an empty log means its entries were deleted.
                return False, (
                    "No keyed entry (hash_version 3) although an audit key is configured: "
                    "the audit log was emptied"
                )
            return True, "Audit log is empty"
        if self._key is not None and self._enabled and not keyed_seen:
            return False, (
                "No keyed entry (hash_version 3) although an audit key is configured: "
                "the keyed entries were removed or rewritten"
            )
        return True, f"Audit chain verified: {count} entries intact"

    def count(self) -> int:
        """Count total audit log entries."""
        row = self._engine.fetchone(f'SELECT COUNT(*) as cnt FROM "{AUDIT_TABLE}"')
        return row["cnt"] if row else 0

    def _hash(self, entry: Any, prev_hash: str, version: int) -> str:
        """Hash an entry (a dict or a row) the way its hash_version says."""
        if version == 1:
            data = (
                f"{entry['timestamp']}|{entry['event_type']}|{entry['user_id']}|"
                f"{entry['action']}|{entry['details']}|{prev_hash}"
            )
        else:
            # log() never stores a BLOB; one written into a hashed column is
            # hashed as {"bytes": hex}, so it is reported as tampered instead of
            # making json.dumps() raise.
            data = json.dumps(
                [entry[field] for field in _HASHED_FIELDS] + [prev_hash],
                default=lambda value: {"bytes": value.hex()},
            )
            if version == KEYED_HASH_VERSION:
                if self._key is None:
                    raise RuntimeError("a keyed hash was requested without an audit key")
                return hmac.new(self._key, data.encode("utf-8"), hashlib.sha256).hexdigest()
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    @staticmethod
    def _hash_matches(stored: Any, expected: str) -> bool:
        # Constant time, so how long a comparison takes says nothing about how
        # much of a keyed hash matched. Compared as bytes: compare_digest() raises
        # on a non-ASCII str, and a stored value can be anything someone wrote.
        if not isinstance(stored, str):
            return False
        return hmac.compare_digest(stored.encode("utf-8"), expected.encode("utf-8"))

    def _newest_entry_is_keyed(self) -> bool:
        # The newest entry is enough: after a keyed entry every valid entry is keyed.
        # It is found by primary key, so this does not scan the log on every start.
        row = self._engine.fetchone(
            f'SELECT hash_version FROM "{AUDIT_TABLE}" ORDER BY id DESC LIMIT 1'
        )
        return row is not None and row["hash_version"] == KEYED_HASH_VERSION

    def _get_last_hash(self) -> str:
        row = self._engine.fetchone(
            f'SELECT entry_hash FROM "{AUDIT_TABLE}" ORDER BY id DESC LIMIT 1'
        )
        return row["entry_hash"] if row else "genesis"

    def _row_to_dict(self, row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "timestamp": row["timestamp"],
            "event_type": row["event_type"],
            "user_id": row["user_id"],
            "username": row["username"],
            "action": row["action"],
            "details": json.loads(row["details"]) if row["details"] else None,
            "ip_address": row["ip_address"],
            "entry_hash": row["entry_hash"],
            "hash_version": row["hash_version"],
        }
