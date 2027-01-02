# SPDX-License-Identifier: MIT
"""Tamper variants that verify_chain() must detect, beyond those in test_unit_audit.py.

test_unit_audit.py edits action, details, username and ip_address, breaks one
prev_hash link and deletes a middle entry. These tests cover the remaining
hashed fields (timestamp, event_type, user_id), a NULL rewritten as the text
"None", reordering, deleting the first entry, relabelling an entry's
hash_version, forging an appended entry, and that unicode content verifies.
"""

import hashlib
import json

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AUDIT_TABLE, AuditLogger

KEY = "tamper-variants-audit-key-32-chars-min"


@pytest.fixture
def engine() -> StorageEngine:
    return StorageEngine(":memory:")


@pytest.fixture
def audit(engine: StorageEngine) -> AuditLogger:
    return AuditLogger(engine)


def _log_three(audit: AuditLogger) -> None:
    audit.log("auth", "login", user_id="u1", username="alice", ip_address="10.0.0.1")
    audit.log("query", "select", user_id="u1", username="alice", details={"table": "t"})
    audit.log("admin", "create_user", user_id="root", username="root", details={"target": "bob"})


def _update(engine: StorageEngine, sql: str, params: tuple = ()) -> None:
    engine.execute(sql, params)
    engine.commit()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("timestamp", "2000-01-01T00:00:00+00:00"),
        ("event_type", "security"),
        ("user_id", "someone_else"),
    ],
)
def test_each_remaining_hashed_field_is_covered(audit, engine, column, value):
    _log_three(audit)
    _update(engine, f'UPDATE "{AUDIT_TABLE}" SET {column} = ? WHERE id = 2', (value,))
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 2")


def test_null_rewritten_as_the_text_none_is_detected(audit, engine):
    # Entry 1 has no details: JSON-hashing keeps NULL and "None" apart.
    _log_three(audit)
    _update(engine, f"UPDATE \"{AUDIT_TABLE}\" SET details = 'None' WHERE id = 1")
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 1")


def test_clearing_a_field_to_null_is_detected(audit, engine):
    _log_three(audit)
    _update(engine, f'UPDATE "{AUDIT_TABLE}" SET user_id = NULL WHERE id = 3')
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 3")


def test_swapping_two_entries_is_detected(audit, engine):
    # Every column, hashes included, is swapped between ids 1 and 2: each row is
    # an authentic entry, only their order changed.
    _log_three(audit)
    cols = (
        "timestamp, event_type, user_id, username, action, details, ip_address, "
        "prev_hash, entry_hash, hash_version"
    )
    first = engine.fetchone(f'SELECT {cols} FROM "{AUDIT_TABLE}" WHERE id = 1')
    second = engine.fetchone(f'SELECT {cols} FROM "{AUDIT_TABLE}" WHERE id = 2')
    assignments = ", ".join(f"{c.strip()} = ?" for c in cols.split(","))
    engine.execute(f'UPDATE "{AUDIT_TABLE}" SET {assignments} WHERE id = 1', tuple(second))
    engine.execute(f'UPDATE "{AUDIT_TABLE}" SET {assignments} WHERE id = 2', tuple(first))
    engine.commit()
    assert audit.verify_chain() == (False, "Chain broken at entry 1: prev_hash mismatch")


def test_deleting_the_first_entry_is_detected(audit, engine):
    # The new first entry no longer links to "genesis".
    _log_three(audit)
    _update(engine, f'DELETE FROM "{AUDIT_TABLE}" WHERE id = 1')
    assert audit.verify_chain() == (False, "Chain broken at entry 2: prev_hash mismatch")


def test_the_earliest_of_several_tampered_entries_is_reported(audit, engine):
    _log_three(audit)
    _update(engine, f"UPDATE \"{AUDIT_TABLE}\" SET action = 'x' WHERE id IN (2, 3)")
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 2")


def test_relabelling_a_version_2_entry_as_version_1_is_detected(audit, engine):
    # Version 1 does not hash username or ip_address; a downgrade must not let a
    # stored version 2 hash pass as a version 1 one.
    _log_three(audit)
    _update(engine, f'UPDATE "{AUDIT_TABLE}" SET hash_version = 1 WHERE id = 2')
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 2")


def test_relabelling_the_first_keyed_entry_as_unkeyed_is_detected(engine):
    audit = AuditLogger(engine, key=KEY)
    audit.log("auth", "login", user_id="u1")
    _update(engine, f'UPDATE "{AUDIT_TABLE}" SET hash_version = 2 WHERE id = 1')
    assert audit.verify_chain() == (False, "Tampered entry detected at ID 1")


def test_forged_entry_appended_with_an_unkeyed_hash_is_detected(engine):
    # Correctly chained to the newest entry and labelled keyed, but hashed with
    # plain SHA-256: what a writer without the key can produce.
    audit = AuditLogger(engine, key=KEY)
    audit.log("auth", "login", user_id="u1")
    head = audit.checkpoint()
    assert head is not None
    fields = ["2026-01-01T00:00:00+00:00", "admin", "u1", "alice", "grant_admin", None, None]
    forged_hash = hashlib.sha256(json.dumps([*fields, head["head"]]).encode()).hexdigest()
    _update(
        engine,
        f'INSERT INTO "{AUDIT_TABLE}" (timestamp, event_type, user_id, username, action, '
        "details, ip_address, prev_hash, entry_hash, hash_version) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 3)",
        (*fields, head["head"], forged_hash),
    )
    assert audit.verify_chain() == (False, f"Tampered entry detected at ID {head['last_id'] + 1}")


def test_unicode_content_round_trips_and_verifies(audit):
    details = {"note": "données — 機密 🔐", "list": ["ä", "ß"]}
    audit.log("auth", "login", user_id="ユーザー", username="Zoë", details=details)
    [entry] = audit.get_logs(user_id="ユーザー")
    assert (entry["username"], entry["details"]) == ("Zoë", details)
    assert audit.verify_chain() == (True, "Audit chain verified: 1 entries intact")
