# SPDX-License-Identifier: MIT
"""Edge cases of JWT verification in edb/auth/jwt_handler.py.

tests/unit/test_unit_jwt_handler.py covers the happy paths and a token
created with a negative lifetime. This file pins what it leaves open:
the exact expiry boundary, iat/exp derived from the clock, tokens
issued in the future, algorithm confusion ("none", a different HMAC),
that the refresh-flow decode still checks the signature, the reserved
``jti`` claim, and non-ASCII claims.

Time is frozen, never slept on: both the handler's clock and PyJWT's
validation clock are replaced with one fixed instant.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from edb.auth.jwt_handler import JWTHandler

SECRET = "unit-test-secret-that-is-long-enough-for-hs512-signing-0123456789"
FROZEN = datetime(2030, 6, 1, 12, 0, 0, tzinfo=UTC)
FROZEN_TS = int(FROZEN.timestamp())


def freeze(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Make both the handler and PyJWT's validator see ``instant`` as now."""

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "_Frozen":  # type: ignore[override]
            return cls.fromtimestamp(instant.timestamp(), tz)

    monkeypatch.setattr("edb.auth.jwt_handler.datetime", _Frozen)
    monkeypatch.setattr("jwt.api_jwt.datetime", _Frozen)


def sign(claims: dict[str, Any], algorithm: str = "HS256", key: str = SECRET) -> str:
    return jwt.encode(claims, key, algorithm=algorithm)


class TestClockDerivedClaims:
    def test_access_token_iat_and_exp_come_from_the_clock(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        handler = JWTHandler(SECRET, access_token_expire_minutes=15)
        payload = handler.verify_token(handler.create_access_token("u1", "alice", "admin"))
        assert payload is not None
        assert payload["iat"] == FROZEN_TS
        assert payload["exp"] == FROZEN_TS + 15 * 60

    def test_refresh_token_iat_and_exp_come_from_the_clock(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        handler = JWTHandler(SECRET, refresh_token_expire_days=2)
        payload = handler.verify_token(handler.create_refresh_token("u1"))
        assert payload is not None
        assert payload["iat"] == FROZEN_TS
        assert payload["exp"] == FROZEN_TS + 2 * 24 * 60 * 60

    def test_access_token_is_valid_until_its_last_second_and_expired_at_exp(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        handler = JWTHandler(SECRET, access_token_expire_minutes=10)
        token = handler.create_access_token("u1", "alice", "admin")

        freeze(monkeypatch, FROZEN + timedelta(minutes=10, seconds=-1))
        assert handler.verify_token(token) is not None

        freeze(monkeypatch, FROZEN + timedelta(minutes=10))
        assert handler.verify_token(token) is None
        # The refresh flow can still read it once expired.
        expired = handler.decode_expired_token(token)
        assert expired is not None
        assert expired["sub"] == "u1"


class TestCraftedTokens:
    def test_token_issued_in_the_future_is_rejected(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        handler = JWTHandler(SECRET)
        token = sign({"sub": "u1", "iat": FROZEN_TS + 60, "exp": FROZEN_TS + 3600})
        assert handler.verify_token(token) is None
        # Skipping the expiry check does not skip the issued-at check.
        assert handler.decode_expired_token(token) is None

    def test_non_numeric_exp_is_rejected(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        token = sign({"sub": "u1", "iat": FROZEN_TS, "exp": "tomorrow"})
        assert JWTHandler(SECRET).verify_token(token) is None

    def test_expired_token_with_a_foreign_signature_is_not_decoded(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        forged = sign(
            {"sub": "mallory", "type": "refresh", "iat": FROZEN_TS - 7200, "exp": FROZEN_TS - 3600},
            key="attacker-secret-attacker-secret-attacker-secret-attacker-secret-00",
        )
        assert JWTHandler(SECRET).decode_expired_token(forged) is None


class TestAlgorithmConfusion:
    def test_unsigned_alg_none_token_is_rejected_by_both_decoders(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        token = jwt.encode(
            {"sub": "mallory", "role": "admin", "type": "access", "exp": FROZEN_TS + 60},
            None,
            algorithm="none",
        )
        handler = JWTHandler(SECRET)
        assert handler.verify_token(token) is None
        assert handler.decode_expired_token(token) is None

    def test_hs512_token_with_the_right_secret_is_rejected_by_an_hs256_handler(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        token = sign({"sub": "u1", "exp": FROZEN_TS + 60}, algorithm="HS512")
        assert JWTHandler(SECRET).verify_token(token) is None

    def test_handler_configured_for_hs512_accepts_only_hs512(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        handler = JWTHandler(SECRET, algorithm="HS512")
        own = handler.create_access_token("u1", "alice", "admin")
        assert jwt.get_unverified_header(own)["alg"] == "HS512"
        assert handler.verify_token(own) is not None
        assert handler.verify_token(sign({"sub": "u1", "exp": FROZEN_TS + 60})) is None


class TestClaims:
    def test_extra_claims_cannot_override_the_jti(self):
        handler = JWTHandler(SECRET)
        token = handler.create_access_token("u1", "alice", "admin", extra_claims={"jti": "fixed"})
        payload = handler.verify_token(token)
        assert payload is not None
        assert payload["jti"] != "fixed"
        assert len(payload["jti"]) == 32

    def test_non_ascii_username_and_role_round_trip(self):
        handler = JWTHandler(SECRET)
        token = handler.create_access_token("u-ß", "Ålice 日本", "rôle")
        payload = handler.verify_token(token)
        assert payload is not None
        assert payload["sub"] == "u-ß"
        assert payload["username"] == "Ålice 日本"
        assert payload["role"] == "rôle"
