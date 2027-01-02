# SPDX-License-Identifier: MIT
"""Clock boundaries of edb/auth/token_blacklist.py, with the clock frozen.

tests/unit/test_unit_token_blacklist.py checks expiry and cutoffs an
hour away from the real clock. This file freezes the module's clock to
pin the exact boundaries: a cutoff recorded part-way through a second,
cleanup_expired() at the second a revoked token expires (in the
whole-second format POST /auth/logout stores), a repeated
revoke_all_for_user() in the same instant, that a second revoke() of
the same jti keeps the first row, and that cutoffs match user ids
exactly.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from edb.auth.token_blacklist import BLACKLIST_TABLE, TokenBlacklist
from edb.core.engine import StorageEngine

# Part-way through a second, so whole-second truncation is visible.
FROZEN = datetime(2030, 6, 1, 12, 0, 0, 750000, tzinfo=UTC)
FROZEN_SECOND = int(FROZEN.timestamp())


def freeze(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "_Frozen":  # type: ignore[override]
            return cls.fromtimestamp(instant.timestamp(), tz)

    monkeypatch.setattr("edb.auth.token_blacklist.datetime", _Frozen)


def logout_expiry(exp: int) -> str:
    """expires_at as POST /auth/logout writes it (routes/auth.py _revoke)."""
    return datetime.fromtimestamp(exp, UTC).isoformat()


@pytest.fixture
def engine() -> StorageEngine:
    return StorageEngine(":memory:")


@pytest.fixture
def bl(engine: StorageEngine) -> TokenBlacklist:
    return TokenBlacklist(engine)


def marker_count(engine: StorageEngine, user_id: str) -> int:
    row = engine.fetchone(
        f'SELECT COUNT(*) AS n FROM "{BLACKLIST_TABLE}" '
        "WHERE user_id = ? AND token_jti GLOB 'user_revoke_*'",
        (user_id,),
    )
    assert row is not None
    return int(row["n"])


class TestCutoffWithinASecond:
    def test_cutoff_part_way_through_a_second_keeps_tokens_from_that_second(self, monkeypatch, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke_all_for_user("u1")
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND - 1) is True
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND) is False

    def test_second_cutoff_in_the_same_instant_writes_nothing(self, monkeypatch, engine, bl):
        freeze(monkeypatch, FROZEN)
        assert bl.revoke_all_for_user("u1") == 1
        assert bl.revoke_all_for_user("u1") == 0
        assert marker_count(engine, "u1") == 1
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND - 1) is True

    def test_later_cutoff_moves_the_boundary_forward(self, monkeypatch, engine, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke_all_for_user("u1")
        freeze(monkeypatch, FROZEN + timedelta(seconds=30))
        bl.revoke_all_for_user("u1")
        assert marker_count(engine, "u1") == 1
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND + 29) is True
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND + 30) is False


class TestCleanupAtTheExpirySecond:
    def test_row_expiring_earlier_in_the_current_second_is_removed(self, monkeypatch, bl):
        bl.revoke("jti-now", user_id="u1", expires_at=logout_expiry(FROZEN_SECOND))
        bl.revoke("jti-next", user_id="u1", expires_at=logout_expiry(FROZEN_SECOND + 1))
        freeze(monkeypatch, FROZEN)  # 0.75 s past jti-now's expiry
        assert bl.cleanup_expired() == 1
        assert bl.is_revoked("jti-now") is False
        assert bl.is_revoked("jti-next") is True

    def test_row_expiring_exactly_now_is_kept(self, monkeypatch, bl):
        bl.revoke("jti-edge", user_id="u1", expires_at=logout_expiry(FROZEN_SECOND))
        freeze(monkeypatch, datetime.fromtimestamp(FROZEN_SECOND, UTC))
        assert bl.cleanup_expired() == 0
        assert bl.is_revoked("jti-edge") is True

    def test_cleanup_keeps_the_cutoff_marker_long_after(self, monkeypatch, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke_all_for_user("u1")
        freeze(monkeypatch, FROZEN + timedelta(days=3650))
        assert bl.cleanup_expired() == 0
        assert bl.is_revoked_for_user("u1", FROZEN_SECOND - 1) is True


class TestRevokeRecords:
    def test_revoked_at_is_the_current_utc_time(self, monkeypatch, engine, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke("jti-t", user_id="u1")
        row = engine.fetchone(
            f'SELECT revoked_at FROM "{BLACKLIST_TABLE}" WHERE token_jti = ?', ("jti-t",)
        )
        assert row is not None
        assert datetime.fromisoformat(row["revoked_at"]) == FROZEN

    def test_second_revoke_of_a_jti_keeps_the_first_row(self, monkeypatch, engine, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke("jti-x", user_id="u1", expires_at=logout_expiry(FROZEN_SECOND + 60))
        freeze(monkeypatch, FROZEN + timedelta(seconds=5))
        bl.revoke("jti-x", user_id="u2", expires_at=None)
        row = engine.fetchone(
            f'SELECT user_id, revoked_at, expires_at FROM "{BLACKLIST_TABLE}" WHERE token_jti = ?',
            ("jti-x",),
        )
        assert row is not None
        assert row["user_id"] == "u1"
        assert datetime.fromisoformat(row["revoked_at"]) == FROZEN
        assert row["expires_at"] == logout_expiry(FROZEN_SECOND + 60)


class TestUserIdMatching:
    @pytest.mark.parametrize(
        "cut, other", [("u1", "u10"), ("u1", "U1"), ("u_", "ux"), ("u%", "u1")]
    )
    def test_cutoff_applies_to_the_exact_user_id_only(self, monkeypatch, bl, cut, other):
        freeze(monkeypatch, FROZEN)
        bl.revoke_all_for_user(cut)
        assert bl.is_revoked_for_user(cut, FROZEN_SECOND - 1) is True
        assert bl.is_revoked_for_user(other, FROZEN_SECOND - 1) is False

    def test_non_ascii_user_id(self, monkeypatch, bl):
        freeze(monkeypatch, FROZEN)
        bl.revoke_all_for_user("usér-日本")
        assert bl.is_revoked_for_user("usér-日本", FROZEN_SECOND - 1) is True
        assert bl.is_revoked_for_user("user-日本", FROZEN_SECOND - 1) is False
