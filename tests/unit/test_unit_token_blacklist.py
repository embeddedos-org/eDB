# SPDX-License-Identifier: MIT
"""Unit tests for JWT token revocation (issue #99 coverage drive).

Covers edb/auth/token_blacklist.py — previously 0% covered — using an
in-memory StorageEngine: revoke, is_revoked, revoke_all_for_user and
cleanup_expired.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

from edb.api.dependencies import AppState
from edb.auth.token_blacklist import BLACKLIST_TABLE, TokenBlacklist
from edb.config import EDBConfig
from edb.core.engine import StorageEngine


def make_blacklist() -> TokenBlacklist:
    return TokenBlacklist(StorageEngine(":memory:"))


class TestRevokeAndCheck:
    def test_revoke_marks_token_revoked(self):
        bl = make_blacklist()
        bl.revoke("jti-abc", user_id="u1")
        assert bl.is_revoked("jti-abc") is True

    def test_unknown_token_not_revoked(self):
        bl = make_blacklist()
        assert bl.is_revoked("jti-never-seen") is False

    def test_revoke_is_idempotent(self):
        bl = make_blacklist()
        bl.revoke("jti-dup", user_id="u1")
        bl.revoke("jti-dup", user_id="u1")
        assert bl.is_revoked("jti-dup") is True

    def test_revoke_stores_metadata(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        bl.revoke("jti-meta", user_id="u9", expires_at="2999-01-01T00:00:00+00:00")
        row = engine.fetchone(
            f'SELECT user_id, expires_at FROM "{BLACKLIST_TABLE}" WHERE token_jti = ?',
            ("jti-meta",),
        )
        assert row is not None
        assert row["user_id"] == "u9"
        assert row["expires_at"] == "2999-01-01T00:00:00+00:00"

    def test_revoke_without_user_id(self):
        bl = make_blacklist()
        bl.revoke("jti-anon")
        assert bl.is_revoked("jti-anon") is True


class TestRevokeAllForUser:
    def test_revoke_all_for_user_returns_count(self):
        bl = make_blacklist()
        count = bl.revoke_all_for_user("u1")
        assert count >= 1


class TestIsRevokedForUser:
    @staticmethod
    def revoke_all(engine: StorageEngine, bl: TokenBlacklist, user_id: str) -> int:
        """Call revoke_all_for_user() and return the second it was recorded in."""
        bl.revoke_all_for_user(user_id)
        row = engine.fetchone(
            f'SELECT MAX(revoked_at) AS revoked_at FROM "{BLACKLIST_TABLE}" WHERE user_id = ?',
            (user_id,),
        )
        assert row is not None
        return int(datetime.fromisoformat(row["revoked_at"]).timestamp())

    def test_tokens_issued_before_the_cutoff_are_revoked(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        cutoff = self.revoke_all(engine, bl, "u1")
        assert bl.is_revoked_for_user("u1", cutoff - 1) is True

    def test_tokens_issued_in_or_after_the_cutoff_second_are_kept(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        cutoff = self.revoke_all(engine, bl, "u1")
        assert bl.is_revoked_for_user("u1", cutoff) is False
        assert bl.is_revoked_for_user("u1", cutoff + 1) is False

    def test_only_the_named_user_is_affected(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        cutoff = self.revoke_all(engine, bl, "u1")
        assert bl.is_revoked_for_user("u2", cutoff - 1) is False

    def test_revoking_one_token_is_not_a_cutoff(self):
        bl = make_blacklist()
        bl.revoke("jti-one", user_id="u1")
        assert bl.is_revoked_for_user("u1", 0) is False

    def test_cutoff_survives_reopening_the_database(self, tmp_path):
        path = str(tmp_path / "blacklist.db")
        engine = StorageEngine(path)
        cutoff = self.revoke_all(engine, TokenBlacklist(engine), "u1")
        engine.close()

        reopened = TokenBlacklist(StorageEngine(path))
        assert reopened.is_revoked_for_user("u1", cutoff - 1) is True
        assert reopened.is_revoked_for_user("u1", cutoff) is False


class TestCleanupExpired:
    def test_cleanup_removes_only_expired(self):
        bl = make_blacklist()
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        bl.revoke("jti-old", expires_at=past)
        bl.revoke("jti-new", expires_at=future)
        bl.revoke("jti-forever")  # no expiry -> never cleaned
        removed = bl.cleanup_expired()
        assert removed == 1
        assert bl.is_revoked("jti-old") is False
        assert bl.is_revoked("jti-new") is True
        assert bl.is_revoked("jti-forever") is True

    def test_cleanup_with_nothing_expired(self):
        bl = make_blacklist()
        assert bl.cleanup_expired() == 0


# eDB#284: is_revoked_for_user() runs on every authenticated request.
class TestUserIndex:
    def test_the_per_user_lookup_uses_an_index_on_user_id(self, monkeypatch):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        # Capture the query is_revoked_for_user() really sends, and explain that.
        sent = []
        real = engine.fetchone

        def spy(sql, params=()):
            sent.append((sql, params))
            return real(sql, params)

        monkeypatch.setattr(engine, "fetchone", spy)
        bl.is_revoked_for_user("u1", 0)
        monkeypatch.undo()
        ((sql, params),) = sent
        plan = " ".join(
            row["detail"] for row in engine.fetchall("EXPLAIN QUERY PLAN " + sql, params)
        )
        assert f"idx{BLACKLIST_TABLE}_user (user_id=?)" in plan

    def test_the_index_holds_only_cutoff_markers(self):
        # A user's own revoked tokens (one per logout or refresh) are not indexed,
        # so a user with many of them still finds the cutoff in one step.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        future = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        for i in range(50):
            bl.revoke(f"jti-{i}", user_id="u1", expires_at=future)
        bl.revoke_all_for_user("u1")
        indexed = engine.fetchone(
            f'SELECT COUNT(*) AS n FROM "{BLACKLIST_TABLE}" '
            f'INDEXED BY "idx{BLACKLIST_TABLE}_user" '
            "WHERE user_id = 'u1' AND token_jti GLOB 'user_revoke_*'"
        )
        definition = engine.fetchone(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
            (f"idx{BLACKLIST_TABLE}_user",),
        )
        assert indexed["n"] == 1
        assert "WHERE token_jti GLOB 'user_revoke_*'" in definition["sql"]

    def test_the_index_is_added_to_an_existing_database(self, tmp_path):
        path = str(tmp_path / "old.db")
        conn = sqlite3.connect(path)
        conn.execute(
            f'CREATE TABLE "{BLACKLIST_TABLE}" (token_jti TEXT PRIMARY KEY, user_id TEXT, '
            "revoked_at TEXT NOT NULL, expires_at TEXT)"
        )
        conn.execute(
            f'INSERT INTO "{BLACKLIST_TABLE}" VALUES (?, ?, ?, NULL)',
            ("user_revoke_u1_x", "u1", "2026-01-01T00:00:00+00:00"),
        )
        conn.commit()
        conn.close()
        bl = TokenBlacklist(StorageEngine(path))
        names = {
            row["name"]
            for row in bl._engine.fetchall(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?",
                (BLACKLIST_TABLE,),
            )
        }
        assert f"idx{BLACKLIST_TABLE}_user" in names
        # Results are unchanged: the marker still revokes older tokens.
        assert bl.is_revoked_for_user("u1", 0) is True


class TestCleanupAtStartup:
    def test_a_locked_database_does_not_stop_the_app_starting(self, tmp_path, monkeypatch, caplog):
        # The first start after upgrading, while another process holds the write
        # lock: creating the index and the cleanup are both skipped, and the next
        # start creates the index.
        config = EDBConfig(db_path=str(tmp_path / "edb.db"), jwt_secret="x" * 40)
        AppState(config).database.close()
        index = f"idx{BLACKLIST_TABLE}_user"
        before_upgrade = sqlite3.connect(config.db_path)
        before_upgrade.execute(f'DROP INDEX "{index}"')
        before_upgrade.commit()
        before_upgrade.close()

        other_process = sqlite3.connect(config.db_path, isolation_level=None)
        other_process.execute("BEGIN EXCLUSIVE")
        real_connect = sqlite3.connect

        def connect(*args, **kwargs):
            kwargs["timeout"] = 0.1  # rather than waiting 5 s for the lock, twice
            return real_connect(*args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", connect)
        try:
            state = AppState(config)
            try:
                assert state.token_blacklist.is_revoked("jti-anything") is False
            finally:
                state.database.close()
        finally:
            other_process.rollback()
            other_process.close()
        assert "Could not create the revocation index" in caplog.text
        assert "Skipped removing expired revoked tokens" in caplog.text

        AppState(config).database.close()
        check = real_connect(config.db_path)
        try:
            assert check.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (index,)).fetchone()
        finally:
            check.close()

    def test_starting_the_app_removes_expired_rows_only(self, tmp_path):
        config = EDBConfig(db_path=str(tmp_path / "edb.db"), jwt_secret="x" * 40)
        bl = TokenBlacklist(StorageEngine(config.db_path))
        past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        bl.revoke("jti-expired", user_id="u1", expires_at=past)
        bl.revoke("jti-live", user_id="u1", expires_at=future)
        bl.revoke_all_for_user("u2")

        state = AppState(config)
        try:
            assert state.token_blacklist.is_revoked("jti-expired") is False
            assert state.token_blacklist.is_revoked("jti-live") is True
            # A cutoff marker has no expiry and is kept.
            assert state.token_blacklist.is_revoked_for_user("u2", 0) is True
        finally:
            state.database.close()
