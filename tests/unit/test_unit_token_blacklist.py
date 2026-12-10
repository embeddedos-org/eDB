# SPDX-License-Identifier: MIT
"""Unit tests for JWT token revocation (issue #99 coverage drive).

Covers edb/auth/token_blacklist.py — previously 0% covered — using an
in-memory StorageEngine: revoke, is_revoked, revoke_all_for_user and
cleanup_expired.
"""

import sqlite3
import time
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


def _markers(engine: StorageEngine, user_id: str) -> list[str]:
    rows = engine.fetchall(
        f'SELECT revoked_at FROM "{BLACKLIST_TABLE}" '
        "WHERE user_id = ? AND token_jti GLOB 'user_revoke_*' ORDER BY revoked_at",
        (user_id,),
    )
    return [r["revoked_at"] for r in rows]


def _stack_markers(engine: StorageEngine, user_id: str, count: int) -> list[str]:
    """Write ``count`` cutoff markers for ``user_id``, an hour apart from a fixed
    time in 2026-01, as a database written before eDB#337 holds them; return
    their times."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    times = [(start + timedelta(hours=i)).isoformat() for i in range(count)]
    for t in times:
        engine.execute(
            f'INSERT INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at) VALUES (?, ?, ?)',
            (f"user_revoke_{user_id}_{t}", user_id, t),
        )
    engine.commit()
    return times


class TestOneCutoffMarkerPerUser:
    """Only a user's newest cutoff marker is kept (eDB#337)."""

    def test_repeated_revoke_all_keeps_one_marker(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        for _ in range(5):
            bl.revoke_all_for_user("u1")
        assert len(_markers(engine, "u1")) == 1

    def test_a_token_from_before_an_older_cutoff_stays_revoked(self):
        # The invariant: deleting a superseded marker never revives a token.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        old_times = _stack_markers(engine, "u1", 2)
        issued_before_both = int(datetime.fromisoformat(old_times[0]).timestamp()) - 60
        bl.revoke_all_for_user("u1")
        bl.cleanup_expired()
        assert len(_markers(engine, "u1")) == 1
        assert bl.is_revoked_for_user("u1", issued_before_both) is True
        between = int(datetime.fromisoformat(old_times[1]).timestamp()) + 60
        assert bl.is_revoked_for_user("u1", between) is True

    def test_other_users_markers_are_untouched(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        bl.revoke_all_for_user("u2")
        for _ in range(3):
            bl.revoke_all_for_user("u1")
        assert (len(_markers(engine, "u1")), len(_markers(engine, "u2"))) == (1, 1)

    def test_cleanup_keeps_each_users_newest_marker_and_other_rows(self):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        u1 = _stack_markers(engine, "u1", 3)
        u2 = _stack_markers(engine, "u2", 1)
        bl.revoke("jti-no-expiry", user_id="u1")  # an ordinary revoked token
        assert bl.cleanup_expired() == 2
        assert _markers(engine, "u1") == [u1[-1]]
        assert _markers(engine, "u2") == u2
        assert bl.is_revoked("jti-no-expiry") is True

    def test_a_marker_dated_after_the_new_one_is_the_one_kept(self):
        # A clock that moved back, or two revocations recorded out of order:
        # the newest by revoked_at, the one is_revoked_for_user() reads, stays.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        future = "2999-01-01T00:00:00+00:00"
        engine.execute(
            f'INSERT INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at) VALUES (?, ?, ?)',
            (f"user_revoke_u1_{future}", "u1", future),
        )
        engine.commit()
        bl.revoke_all_for_user("u1")
        assert _markers(engine, "u1") == [future]

    def test_a_failed_prune_does_not_undo_or_fail_the_revocation(self, monkeypatch, caplog):
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)

        def locked(user_id=None):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(bl, "_prune_markers", locked)
        assert bl.revoke_all_for_user("u1") == 1
        assert bl.is_revoked_for_user("u1", 0) is True
        assert "Could not prune older revocation markers" in caplog.text

    def test_cleanup_without_the_index_keeps_each_users_newest_and_is_fast(self):
        # The upgrade case #337 is about: an old database full of markers,
        # opened while the index could not be created. Measured on CPython
        # 3.11.7 / SQLite 3.41.2, arm64 macOS: the previous correlated MAX()
        # per row took 26.6 s for these 20,000 markers, this query 0.014 s
        # (measured independently on x86_64 Linux, CPython 3.14 / SQLite 3.46:
        # 0.017 s against 24.9 s). The 5 s bound is far above the new time and
        # 5x below the old: if it fails, either the runner is extremely slow
        # or the quadratic query is back.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        engine.execute(f'DROP INDEX "idx{BLACKLIST_TABLE}_user"')
        users = [f"u{n}" for n in range(2000)]
        start = datetime(2026, 1, 1, tzinfo=UTC)
        engine.executemany(
            f'INSERT INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at) VALUES (?, ?, ?)',
            [
                (f"user_revoke_{u}_{i}", u, (start + timedelta(minutes=i)).isoformat())
                for u in users
                for i in range(10)
            ],
        )
        engine.commit()
        began = time.perf_counter()
        assert bl.cleanup_expired() == 2000 * 9
        assert time.perf_counter() - began < 5
        newest = (start + timedelta(minutes=9)).isoformat()
        assert _markers(engine, "u0") == [newest]
        assert _markers(engine, "u1999") == [newest]

    def test_two_markers_at_the_newest_time_leave_one(self):
        # Both carry the same cutoff, so keeping either revokes the same tokens.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        same = "2026-01-01T00:00:00+00:00"
        for jti in ("user_revoke_u1_a", "user_revoke_u1_b"):
            engine.execute(
                f'INSERT INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at) VALUES (?, ?, ?)',
                (jti, "u1", same),
            )
        engine.commit()
        assert bl.cleanup_expired() == 1
        assert _markers(engine, "u1") == [same]
        assert bl.is_revoked_for_user("u1", 0) is True

    def test_a_marker_without_a_user_is_removed(self):
        # Never read (is_revoked_for_user() filters on user_id), so never kept.
        engine = StorageEngine(":memory:")
        bl = TokenBlacklist(engine)
        engine.execute(
            f'INSERT INTO "{BLACKLIST_TABLE}" (token_jti, user_id, revoked_at) VALUES (?, ?, ?)',
            ("user_revoke_orphan", None, "2026-01-01T00:00:00+00:00"),
        )
        engine.commit()
        bl.revoke_all_for_user("u1")
        assert bl.cleanup_expired() == 1
        assert _markers(engine, "u1") != []
        orphans = engine.fetchone(
            f'SELECT COUNT(*) AS n FROM "{BLACKLIST_TABLE}" WHERE user_id IS NULL'
        )
        assert orphans["n"] == 0

    def test_starting_the_app_prunes_stacked_markers(self, tmp_path):
        config = EDBConfig(db_path=str(tmp_path / "edb.db"), jwt_secret="x" * 40)
        engine = StorageEngine(config.db_path)
        TokenBlacklist(engine)
        times = _stack_markers(engine, "u1", 4)
        engine.close()

        state = AppState(config)
        try:
            assert _markers(state.database.engine, "u1") == [times[-1]]
        finally:
            state.database.close()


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
