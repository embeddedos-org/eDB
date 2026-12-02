# SPDX-License-Identifier: MIT
"""Unit tests for the tamper-evident audit log (issue #88 coverage drive).

Covers edb/security/audit.py — previously at ~26% with no dedicated
test module. Pins the hash-chain contract end to end: entries link
to their predecessor (genesis for the first), verification detects
both edited payloads and broken links, and retrieval filters and
pagination behave as the API layer expects.
"""

import hashlib
import sqlite3
import threading

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AUDIT_TABLE, AuditLogger


@pytest.fixture
def engine() -> StorageEngine:
    return StorageEngine(":memory:")


@pytest.fixture
def audit(engine) -> AuditLogger:
    return AuditLogger(engine)


def _log_three(audit: AuditLogger) -> list[int]:
    ids = []
    ids.append(audit.log("auth", "login", user_id="u1", username="alice",
                         details={"ip": "10.0.0.1"}, ip_address="10.0.0.1"))
    ids.append(audit.log("query", "select", user_id="u1", username="alice"))
    ids.append(audit.log("admin", "create_user", user_id="root",
                         username="root", details={"target": "bob"}))
    return ids


class TestLogging:
    def test_log_returns_increasing_ids(self, audit):
        ids = _log_three(audit)
        assert ids[0] >= 1
        assert ids[0] < ids[1] < ids[2]

    def test_count_tracks_entries(self, audit):
        assert audit.count() == 0
        _log_three(audit)
        assert audit.count() == 3

    def test_first_entry_links_to_genesis(self, audit, engine):
        _log_three(audit)
        rows = engine.fetchall(
            f'SELECT prev_hash FROM "{AUDIT_TABLE}" ORDER BY id ASC')
        assert rows[0]["prev_hash"] == "genesis"
        # Every later row links to an actual entry hash (checked in
        # full by verify_chain); here: none of them is genesis.
        assert all(r["prev_hash"] != "genesis" for r in rows[1:])


class TestRetrieval:
    def test_get_logs_newest_first_with_fields(self, audit):
        _log_three(audit)
        logs = audit.get_logs()
        assert [entry["action"] for entry in logs] == [
            "create_user", "select", "login"]
        first = logs[-1]
        assert first["event_type"] == "auth"
        assert first["username"] == "alice"
        assert first["details"] == {"ip": "10.0.0.1"}
        assert first["ip_address"] == "10.0.0.1"
        assert len(first["entry_hash"]) == 64
        assert first["hash_version"] == 2

    def test_details_round_trip_and_absence(self, audit):
        _log_three(audit)
        by_action = {e["action"]: e for e in audit.get_logs()}
        assert by_action["create_user"]["details"] == {"target": "bob"}
        assert by_action["select"]["details"] is None
        assert by_action["select"]["ip_address"] is None

    def test_filter_by_event_type(self, audit):
        _log_three(audit)
        logs = audit.get_logs(event_type="auth")
        assert len(logs) == 1
        assert logs[0]["action"] == "login"

    def test_filter_by_user(self, audit):
        _log_three(audit)
        assert len(audit.get_logs(user_id="u1")) == 2
        assert len(audit.get_logs(user_id="root")) == 1
        assert audit.get_logs(user_id="nobody") == []

    def test_filter_by_both(self, audit):
        _log_three(audit)
        logs = audit.get_logs(event_type="query", user_id="u1")
        assert len(logs) == 1
        assert logs[0]["action"] == "select"

    def test_limit_and_offset(self, audit):
        _log_three(audit)
        page1 = audit.get_logs(limit=2, offset=0)
        page2 = audit.get_logs(limit=2, offset=2)
        assert len(page1) == 2
        assert len(page2) == 1
        assert page1[-1]["id"] > page2[0]["id"]

    # eDB#217: the logger checks limit and offset itself, not only the route.
    @pytest.mark.parametrize(
        "kwargs",
        [{"limit": -1}, {"limit": 0}, {"limit": 2**63}, {"offset": -1}, {"offset": 2**63}],
    )
    def test_get_logs_rejects_a_limit_or_offset_out_of_range(self, audit, kwargs):
        _log_three(audit)
        with pytest.raises(ValueError, match="must be between"):
            audit.get_logs(**kwargs)

    @pytest.mark.parametrize(
        "kwargs", [{"limit": "-1"}, {"limit": -1.0}, {"offset": "-3"}, {"limit": True}]
    )
    def test_get_logs_rejects_a_limit_or_offset_that_is_not_an_int(self, audit, kwargs):
        _log_three(audit)
        with pytest.raises(TypeError, match="must be an int"):
            audit.get_logs(**kwargs)

    def test_get_logs_accepts_the_smallest_and_largest_values(self, audit):
        _log_three(audit)
        assert len(audit.get_logs(limit=1, offset=0)) == 1
        assert len(audit.get_logs(limit=2**63 - 1)) == 3
        assert audit.get_logs(offset=2**63 - 1) == []


class TestVerifyChain:
    def test_empty_log_verifies(self, audit):
        ok, message = audit.verify_chain()
        assert ok is True
        assert "empty" in message

    def test_intact_chain_verifies(self, audit):
        _log_three(audit)
        ok, message = audit.verify_chain()
        assert ok is True
        assert "3 entries" in message

    def test_tampered_payload_detected(self, audit, engine):
        _log_three(audit)
        engine.execute(
            f'UPDATE "{AUDIT_TABLE}" SET action = ? WHERE id = 2',
            ("drop_table",))
        engine.commit()
        ok, message = audit.verify_chain()
        assert ok is False
        assert "Tampered" in message

    def test_tampered_details_detected(self, audit, engine):
        _log_three(audit)
        engine.execute(
            f'UPDATE "{AUDIT_TABLE}" SET details = ? WHERE id = 1',
            ('{"ip": "6.6.6.6"}',))
        engine.commit()
        ok, _ = audit.verify_chain()
        assert ok is False

    def test_broken_link_detected(self, audit, engine):
        _log_three(audit)
        engine.execute(
            f'UPDATE "{AUDIT_TABLE}" SET prev_hash = ? WHERE id = 3',
            ("deadbeef",))
        engine.commit()
        ok, message = audit.verify_chain()
        assert ok is False
        assert "prev_hash mismatch" in message

    def test_deleted_middle_entry_breaks_chain(self, audit, engine):
        _log_three(audit)
        engine.execute(f'DELETE FROM "{AUDIT_TABLE}" WHERE id = 2')
        engine.commit()
        ok, _ = audit.verify_chain()
        assert ok is False

    @pytest.mark.parametrize(
        ("column", "value"), [("username", "admin"), ("ip_address", "6.6.6.6")]
    )
    def test_tampered_username_or_ip_address_detected(self, audit, engine, column, value):
        _log_three(audit)
        engine.execute(f'UPDATE "{AUDIT_TABLE}" SET {column} = ? WHERE id = 1', (value,))
        engine.commit()
        ok, message = audit.verify_chain()
        assert ok is False
        assert "Tampered entry detected at ID 1" in message

    def test_unknown_hash_version_detected(self, audit, engine):
        _log_three(audit)
        engine.execute(f'UPDATE "{AUDIT_TABLE}" SET hash_version = 4 WHERE id = 2')
        engine.commit()
        assert audit.verify_chain() == (False, "Tampered entry detected at ID 2: hash_version 4")

    def test_blob_in_hashed_column_reported_as_tampered(self, audit, engine):
        _log_three(audit)
        engine.execute(f"UPDATE \"{AUDIT_TABLE}\" SET username = X'00' WHERE id = 1")
        engine.commit()
        assert audit.verify_chain() == (False, "Tampered entry detected at ID 1")

    def test_old_format_entry_after_new_ones_still_verifies(self, audit, engine):
        # An older eDB sharing the database still writes version 1 entries.
        _log_three(audit)
        last = engine.fetchone(f'SELECT entry_hash FROM "{AUDIT_TABLE}" ORDER BY id DESC LIMIT 1')
        row = {"timestamp": "2026-01-01T00:00:00+00:00", "event_type": "auth",
               "user_id": "u2", "action": "login", "details": None}
        engine.execute(
            f'INSERT INTO "{AUDIT_TABLE}" (timestamp, event_type, user_id, username, '
            "action, details, ip_address, prev_hash, entry_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["timestamp"], "auth", "u2", "bob", "login", None, None,
             last["entry_hash"], _version_1_hash(row, last["entry_hash"])),
        )
        engine.commit()
        assert audit.verify_chain() == (True, "Audit chain verified: 4 entries intact")


class TestCheckpoint:
    def test_empty_log_has_no_checkpoint(self, audit):
        assert audit.checkpoint() is None

    def test_checkpoint_is_the_newest_entry(self, audit, engine):
        _log_three(audit)
        row = engine.fetchone(f'SELECT id, entry_hash FROM "{AUDIT_TABLE}" ORDER BY id DESC LIMIT 1')
        assert audit.checkpoint() == {"last_id": row["id"], "head": row["entry_hash"]}
        assert audit.verify_checkpoint(**audit.checkpoint()) == (
            True,
            f"Checkpoint entry {row['id']} is present and unchanged",
        )

    def test_deleted_newest_entries_detected(self, audit, engine):
        # #236: deleting the newest entries leaves a valid, shorter chain.
        _log_three(audit)
        saved = audit.checkpoint()
        engine.execute(f'DELETE FROM "{AUDIT_TABLE}" WHERE id >= 2')
        engine.commit()
        assert audit.verify_chain() == (True, "Audit chain verified: 1 entries intact")
        assert audit.verify_checkpoint(**saved) == (
            False,
            f"Checkpoint entry {saved['last_id']} is missing: entries were deleted",
        )

    def test_replaced_checkpoint_entry_detected(self, audit, engine):
        # The newest entry rewritten with a recomputed hash keeps the chain valid.
        _log_three(audit)
        saved = audit.checkpoint()
        row = engine.fetchone(f'SELECT * FROM "{AUDIT_TABLE}" WHERE id = ?', (saved["last_id"],))
        forged = {**dict(row), "action": "nothing_happened"}
        engine.execute(
            f'UPDATE "{AUDIT_TABLE}" SET action = ?, entry_hash = ? WHERE id = ?',
            ("nothing_happened", audit._hash(forged, row["prev_hash"], row["hash_version"]),
             saved["last_id"]),
        )
        engine.commit()
        assert audit.verify_chain()[0] is True
        assert audit.verify_checkpoint(**saved) == (
            False,
            f"Checkpoint entry {saved['last_id']} has a different hash: it was replaced",
        )

    def test_entries_after_the_checkpoint_keep_it_valid(self, audit):
        _log_three(audit)
        saved = audit.checkpoint()
        audit.log("auth", "logout", user_id="u1")
        assert audit.verify_checkpoint(**saved)[0] is True

    @pytest.mark.parametrize("last_id", [0, -1, 2**63])
    def test_out_of_range_checkpoint_id_is_reported_not_raised(self, audit, last_id):
        # 2**63 does not fit SQLite's INTEGER and would raise OverflowError.
        assert audit.verify_checkpoint(last_id, "x") == (
            False,
            f"Checkpoint entry {last_id} is not a valid entry id",
        )

    def test_checkpoint_id_above_the_sequence_names_both_causes(self, audit, engine):
        _log_three(audit)
        assert audit.verify_checkpoint(99, "abc") == (
            False,
            "Checkpoint entry 99 is not in this log: entries were deleted, "
            "or the checkpoint is from a different log",
        )

    def test_rolled_back_sequence_cannot_hide_a_deletion(self, audit, engine):
        # Truncating the log and rolling sqlite_sequence back (possible through
        # POST /sql/execute) must not turn "deleted" into a harmless explanation.
        _log_three(audit)
        saved = audit.checkpoint()
        engine.execute(f'DELETE FROM "{AUDIT_TABLE}" WHERE id >= 2')
        engine.execute("UPDATE sqlite_sequence SET seq = 1 WHERE name = ?", (AUDIT_TABLE,))
        engine.commit()
        is_valid, message = audit.verify_checkpoint(**saved)
        assert is_valid is False
        assert "entries were deleted" in message

    def test_checkpoint_hash_is_compared_in_constant_time(self, audit, monkeypatch):
        _log_three(audit)
        saved = audit.checkpoint()
        compared = []
        real = AuditLogger._hash_matches

        def spy(stored, expected):
            compared.append((stored, expected))
            return real(stored, expected)

        monkeypatch.setattr(AuditLogger, "_hash_matches", staticmethod(spy))
        assert audit.verify_checkpoint(**saved)[0] is True
        assert compared == [(saved["head"], saved["head"])]

    def test_binary_entry_hash_checkpoint_is_returned_as_hex(self, audit, engine):
        _log_three(audit)
        engine.execute(f"UPDATE \"{AUDIT_TABLE}\" SET entry_hash = X'FF' WHERE id = 3")
        engine.commit()
        assert audit.checkpoint() == {"last_id": 3, "head": "ff"}


def _version_1_hash(row, prev_hash: str) -> str:
    data = (
        f"{row['timestamp']}|{row['event_type']}|{row['user_id']}|"
        f"{row['action']}|{row['details']}|{prev_hash}"
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class TestLogWrittenBeforeHashVersion:
    def test_old_log_still_verifies_and_new_entries_chain_onto_it(self, engine):
        # The table as it was before hash_version, with two version 1 entries.
        engine.execute(f"""
            CREATE TABLE "{AUDIT_TABLE}" (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL, event_type TEXT NOT NULL,
                user_id TEXT, username TEXT, action TEXT NOT NULL,
                details TEXT, ip_address TEXT,
                prev_hash TEXT NOT NULL, entry_hash TEXT NOT NULL
            )
        """)
        prev_hash = "genesis"
        for action in ("login", "logout"):
            row = {"timestamp": "2026-01-01T00:00:00+00:00", "event_type": "auth",
                   "user_id": "u1", "action": action, "details": None}
            entry_hash = _version_1_hash(row, prev_hash)
            engine.execute(
                f'INSERT INTO "{AUDIT_TABLE}" (timestamp, event_type, user_id, username, '
                "action, details, ip_address, prev_hash, entry_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["timestamp"], "auth", "u1", "alice", action, None, None,
                 prev_hash, entry_hash),
            )
            prev_hash = entry_hash
        engine.commit()

        audit = AuditLogger(engine)
        assert audit.verify_chain() == (True, "Audit chain verified: 2 entries intact")
        audit.log("auth", "login", user_id="u1", username="alice")
        assert audit.verify_chain() == (True, "Audit chain verified: 3 entries intact")
        versions = engine.fetchall(f'SELECT hash_version FROM "{AUDIT_TABLE}" ORDER BY id')
        assert [row["hash_version"] for row in versions] == [1, 1, 2]

    def test_column_added_by_another_process_meanwhile_is_ignored(self, engine, monkeypatch):
        # Another process adds hash_version between this one's check and its
        # ALTER TABLE, so ALTER TABLE fails with "duplicate column name".
        AuditLogger(engine)
        _hide_hash_version_column(engine, monkeypatch)
        audit = AuditLogger(engine)
        audit.log("auth", "login", user_id="u1")
        assert audit.count() == 1

    def test_other_errors_adding_the_column_are_raised(self, engine, monkeypatch):
        AuditLogger(engine)
        _hide_hash_version_column(engine, monkeypatch)
        execute = engine.execute

        def locked_alter_table(sql, params=()):
            if sql.startswith("ALTER TABLE"):
                raise sqlite3.OperationalError("database is locked")
            return execute(sql, params)

        monkeypatch.setattr(engine, "execute", locked_alter_table)
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            AuditLogger(engine)


def _hide_hash_version_column(engine, monkeypatch):
    """Make the column check miss hash_version, as if it were not added yet."""
    fetchall = engine.fetchall

    def columns_without_hash_version(sql, params=()):
        rows = fetchall(sql, params)
        if sql.startswith("PRAGMA table_info"):
            rows = [row for row in rows if row["name"] != "hash_version"]
        return rows

    monkeypatch.setattr(engine, "fetchall", columns_without_hash_version)


class TestReopen:
    def test_second_logger_sees_existing_chain(self, engine):
        first = AuditLogger(engine)
        first.log("auth", "login", user_id="u1")
        # Constructing a second logger over the same engine (as the
        # API dependencies module does per app state) must neither
        # wipe nor fork the chain.
        second = AuditLogger(engine)
        assert second.count() == 1
        second.log("auth", "logout", user_id="u1")
        ok, _ = second.verify_chain()
        assert ok is True
        assert second.count() == 2


class TestConcurrentLogging:
    def test_concurrent_writers_keep_a_single_chain(self, tmp_path):
        # A file database, because each thread opens its own connection and
        # every thread's ":memory:" database would be a different, empty one.
        audit = AuditLogger(StorageEngine(str(tmp_path / "audit.db")))

        def write():
            for _ in range(50):
                audit.log("query", "select")

        threads = [threading.Thread(target=write) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert audit.count() == 400
        assert audit.verify_chain() == (True, "Audit chain verified: 400 entries intact")


KEY = "test-audit-key-at-least-32-characters"


def _versions(engine):
    rows = engine.fetchall(f'SELECT hash_version FROM "{AUDIT_TABLE}" ORDER BY id')
    return [row["hash_version"] for row in rows]


def _rewrite_without_the_key(engine):
    """Rewrite every entry as version 2 with valid SHA-256 hashes: what anyone who
    can write the database but does not have the key is able to do."""
    unkeyed = AuditLogger(engine)
    prev_hash = "genesis"
    for row in engine.fetchall(f'SELECT * FROM "{AUDIT_TABLE}" ORDER BY id'):
        entry_hash = unkeyed._hash(row, prev_hash, 2)
        engine.execute(
            f'UPDATE "{AUDIT_TABLE}" SET hash_version = 2, prev_hash = ?, entry_hash = ? '
            "WHERE id = ?",
            (prev_hash, entry_hash, row["id"]),
        )
        prev_hash = entry_hash
    engine.commit()


class TestKeyedHash:
    def test_keyed_logger_writes_version_3_entries_that_verify(self, engine):
        audit = AuditLogger(engine, key=KEY)
        _log_three(audit)
        assert _versions(engine) == [3, 3, 3, 3]  # the audit_key_enabled entry, then three
        assert audit.get_logs()[-1]["action"] == "audit_key_enabled"
        assert audit.verify_chain() == (True, "Audit chain verified: 4 entries intact")

    def test_edited_keyed_entry_detected(self, engine):
        audit = AuditLogger(engine, key=KEY)
        _log_three(audit)
        engine.execute(f'UPDATE "{AUDIT_TABLE}" SET username = ? WHERE id = 2', ("admin",))
        engine.commit()
        assert audit.verify_chain() == (False, "Tampered entry detected at ID 2")

    def test_log_rewritten_without_the_key_detected(self, engine):
        # The attack from #236: change an entry and recompute every hash after it.
        audit = AuditLogger(engine, key=KEY)
        _log_three(audit)
        engine.execute(f'UPDATE "{AUDIT_TABLE}" SET action = ? WHERE id = 2', ("nothing_happened",))
        _rewrite_without_the_key(engine)
        assert AuditLogger(engine).verify_chain()[0] is True  # passes without the key
        ok, message = audit.verify_chain()
        assert ok is False
        assert "No keyed entry" in message

    def test_unkeyed_entry_after_a_keyed_one_detected(self, engine):
        audit = AuditLogger(engine, key=KEY)
        AuditLogger(engine).log("auth", "login", user_id="u1")  # an eDB without the key
        assert _versions(engine) == [3, 2]
        assert audit.verify_chain() == (False, "Tampered entry detected at ID 2: hash_version 2")

    def test_wrong_key_does_not_verify(self, engine):
        AuditLogger(engine, key=KEY).log("auth", "login", user_id="u1")
        assert AuditLogger(engine, key="another-key").verify_chain() == (
            False,
            "Tampered entry detected at ID 1",
        )

    def test_keyed_log_without_a_key_reports_it_cannot_verify(self, engine):
        AuditLogger(engine, key=KEY).log("auth", "login", user_id="u1")
        ok, message = AuditLogger(engine).verify_chain()
        assert ok is False
        assert message == (
            "Cannot verify entry 1: it is keyed (hash_version 3) and no audit key is configured"
        )

    def test_enabling_a_key_on_an_existing_log(self, engine):
        before = AuditLogger(engine)
        _log_three(before)
        after = AuditLogger(engine, key=KEY)
        after.log("auth", "logout", user_id="u1")
        assert _versions(engine) == [2, 2, 2, 3, 3]
        assert after.verify_chain() == (True, "Audit chain verified: 5 entries intact")

    def test_marker_written_once(self, engine):
        AuditLogger(engine, key=KEY)
        AuditLogger(engine, key=KEY)
        assert _versions(engine) == [3]

    def test_emptied_keyed_log_detected(self, engine):
        audit = AuditLogger(engine, key=KEY)
        audit.log("auth", "login", user_id="u1")
        engine.execute(f'DELETE FROM "{AUDIT_TABLE}"')
        engine.commit()
        assert audit.verify_chain() == (
            False,
            "No keyed entry (hash_version 3) although an audit key is configured: "
            "the audit log was emptied",
        )

    @pytest.mark.parametrize("stored", ["\u00e9" * 64, "short", b"\xff"])
    def test_any_stored_hash_is_compared_without_raising(self, audit, engine, stored):
        # hmac.compare_digest() raises TypeError on a non-ASCII str or a str and bytes.
        _log_three(audit)
        engine.execute(f'UPDATE "{AUDIT_TABLE}" SET entry_hash = ? WHERE id = 1', (stored,))
        engine.commit()
        assert audit.verify_chain() == (False, "Tampered entry detected at ID 1")

    def test_keyed_hash_without_a_key_raises(self, engine):
        row = {"timestamp": "t", "event_type": "e", "user_id": None, "username": None,
               "action": "a", "details": None, "ip_address": None}
        with pytest.raises(RuntimeError, match="without an audit key"):
            AuditLogger(engine)._hash(row, "genesis", 3)


def test_app_state_passes_the_configured_key(tmp_path):
    from edb.api.dependencies import AppState
    from edb.config import EDBConfig

    config = EDBConfig(
        db_path=str(tmp_path / "edb.db"),
        jwt_secret="j" * 40,
        encryption_key="e" * 40,
        audit_key=KEY,
    )
    state = AppState(config)
    assert _versions(state.database.engine) == [3]
    assert state.audit.verify_chain() == (True, "Audit chain verified: 1 entries intact")


def test_config_rejects_a_short_audit_key():
    from pydantic import ValidationError

    from edb.config import EDBConfig

    with pytest.raises(ValidationError, match="at least 32 characters"):
        EDBConfig(jwt_secret="j" * 40, encryption_key="e" * 40, audit_key="short")
