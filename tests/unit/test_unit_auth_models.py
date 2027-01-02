# SPDX-License-Identifier: MIT
"""Validation rules of the request/response models in edb/auth/models.py.

No unit test exercises these Pydantic models directly; the API tests only
reach a few of their limits. This file pins the field boundaries
(username 3..50 characters, password 8..128), that the public
registration body cannot carry a role, that UserResponse never carries
the password hash, role parsing, and that TokenPair accepts the token
pair JWTHandler builds.
"""

import pytest
from pydantic import ValidationError

from edb.auth.jwt_handler import JWTHandler
from edb.auth.models import (
    USERNAME_MAX_LENGTH,
    USERNAME_MIN_LENGTH,
    LogoutRequest,
    PasswordChangeRequest,
    Role,
    TokenPair,
    User,
    UserCreate,
    UserRegister,
    UserResponse,
)

PASSWORD = "Str0ng!Passw0rd"


class TestUsernameLength:
    @pytest.mark.parametrize("model", [UserCreate, UserRegister])
    def test_minimum_and_maximum_lengths_are_inclusive(self, model):
        model(username="a" * USERNAME_MIN_LENGTH, password=PASSWORD)
        model(username="a" * USERNAME_MAX_LENGTH, password=PASSWORD)

    @pytest.mark.parametrize("model", [UserCreate, UserRegister])
    @pytest.mark.parametrize("length", [USERNAME_MIN_LENGTH - 1, USERNAME_MAX_LENGTH + 1])
    def test_one_past_either_limit_is_refused(self, model, length):
        with pytest.raises(ValidationError) as excinfo:
            model(username="a" * length, password=PASSWORD)
        assert excinfo.value.errors()[0]["loc"] == ("username",)

    def test_length_counts_characters_not_bytes(self):
        # 3 characters (9 bytes) is long enough; 50 characters (150 bytes) is not too long.
        assert UserCreate(username="日本語", password=PASSWORD).username == "日本語"
        UserCreate(username="語" * USERNAME_MAX_LENGTH, password=PASSWORD)
        with pytest.raises(ValidationError):
            UserCreate(username="日本", password=PASSWORD)


class TestPasswordLength:
    @pytest.mark.parametrize(
        "model, field, extra",
        [
            (UserCreate, "password", {"username": "alice"}),
            (UserRegister, "password", {"username": "alice"}),
            (PasswordChangeRequest, "new_password", {"current_password": "old"}),
        ],
    )
    def test_8_to_128_characters_inclusive(self, model, field, extra):
        model(**extra, **{field: "p" * 8})
        model(**extra, **{field: "p" * 128})
        for bad in ("p" * 7, "p" * 129):
            with pytest.raises(ValidationError) as excinfo:
                model(**extra, **{field: bad})
            assert excinfo.value.errors()[0]["loc"] == (field,)

    def test_current_password_has_no_length_rule(self):
        # A wrong (even empty) current password must reach the check, not fail validation.
        assert (
            PasswordChangeRequest(current_password="", new_password="p" * 8).current_password == ""
        )


class TestRoles:
    def test_registration_body_cannot_carry_a_role(self):
        body = UserRegister(username="mallory", password=PASSWORD, role="admin")  # type: ignore[call-arg]
        assert "role" not in body.model_dump()
        assert not hasattr(body, "role")

    def test_user_create_parses_role_strings_and_defaults_to_read_only(self):
        assert UserCreate(username="alice", password=PASSWORD).role is Role.READ_ONLY
        assert UserCreate(username="alice", password=PASSWORD, role="admin").role is Role.ADMIN  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            UserCreate(username="alice", password=PASSWORD, role="superuser")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            UserCreate(username="alice", password=PASSWORD, role="ADMIN")  # type: ignore[arg-type]

    def test_user_defaults_are_read_only_and_active(self):
        user = User(id="u1", username="alice", password_hash="h")
        assert user.role is Role.READ_ONLY
        assert user.is_active is True


class TestResponses:
    def test_user_response_drops_the_password_hash(self):
        user = User(id="u1", username="alice", password_hash="$2b$12$secret", role=Role.ADMIN)
        response = UserResponse.model_validate(user.model_dump())
        dumped = response.model_dump()
        assert "password_hash" not in dumped
        assert "$2b$12$secret" not in response.model_dump_json()
        assert dumped["role"] is Role.ADMIN

    def test_token_pair_accepts_what_jwt_handler_builds(self):
        pair = JWTHandler(
            "unit-test-secret-of-at-least-32-bytes", access_token_expire_minutes=15
        ).create_token_pair("u1", "alice", "admin")
        model = TokenPair(**pair)  # type: ignore[arg-type]
        assert model.expires_in == 15 * 60
        assert model.token_type == "bearer"
        assert model.access_token == pair["access_token"]

    def test_token_pair_and_logout_defaults(self):
        pair = TokenPair(access_token="a", refresh_token="r")
        assert pair.token_type == "bearer"
        assert pair.expires_in == 3600
        assert LogoutRequest().refresh_token is None
