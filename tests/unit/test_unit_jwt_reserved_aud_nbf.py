# SPDX-License-Identifier: MIT
"""extra_claims cannot set aud or nbf, so the access token still verifies.

create_access_token() drops reserved names from extra_claims so that they
cannot break the token, but aud and nbf were not in the set: verify_token()
passes no audience, so PyJWT refused every token carrying aud, and a future
nbf made the token unusable.
"""

import time

import pytest

from edb.auth.jwt_handler import JWTHandler


@pytest.fixture
def handler() -> JWTHandler:
    return JWTHandler("s" * 32)


@pytest.mark.parametrize(
    "claims", [{"aud": "edb"}, {"aud": ["a", "b"]}, {"nbf": int(time.time()) + 3600}]
)
def test_token_with_reserved_extra_claim_still_verifies(handler: JWTHandler, claims: dict) -> None:
    token = handler.create_access_token("u1", "alice", "admin", extra_claims=claims)
    payload = handler.verify_token(token)
    assert payload is not None
    assert payload["sub"] == "u1"
    for key in claims:
        assert key not in payload


def test_other_extra_claims_are_kept(handler: JWTHandler) -> None:
    token = handler.create_access_token(
        "u1", "alice", "admin", extra_claims={"aud": "edb", "tenant": "t-9"}
    )
    payload = handler.verify_token(token)
    assert payload is not None
    assert payload["tenant"] == "t-9"
