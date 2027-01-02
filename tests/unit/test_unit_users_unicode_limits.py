# SPDX-License-Identifier: MIT
"""Boundaries, non-ASCII input and timestamps in edb/auth/users.py.

tests/unit/test_unit_users.py covers each password rule with ASCII
input, a 73-byte password and the main user-management paths. This file
pins what it leaves open: the 12-character and 72-byte boundaries
themselves, which characters do not count towards the character-class
rules, non-ASCII and case-differing usernames, that a refused password
change leaves the old password in place and other users alone, and the
created_at / updated_at timestamps (with the module clock frozen).
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from edb.auth.models import Role, UserCreate
from edb.auth.users import MAX_PASSWORD_BYTES, UserManager, validate_password_strength
from edb.core.engine import StorageEngine

STRONG = "Str0ng!Passw0rd"
STRONG2 = "An0ther!Str0ng"
FROZEN = datetime(2030, 6, 1, 12, 0, 0, tzinfo=UTC)


def make_manager() -> UserManager:
    return UserManager(StorageEngine(":memory:"))


def freeze(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "_Frozen":  # type: ignore[override]
            return cls.fromtimestamp(instant.timestamp(), tz)

    monkeypatch.setattr("edb.auth.users.datetime", _Frozen)


class TestPasswordBoundaries:
    def test_exactly_twelve_characters_passes_and_eleven_fails(self):
        validate_password_strength("Abcdefgh1!xy")
        with pytest.raises(ValueError) as excinfo:
            validate_password_strength("Abcdefg1!xy")
        message = str(excinfo.value)
        assert "at least 12 characters" in message
        assert "uppercase" not in message
        assert "special" not in message

    def test_exactly_72_bytes_of_multibyte_text_is_accepted_and_logs_in(self):
        # 4 + 2*3 + 62 = 72 bytes in UTF-8, 72 - 3 = 69 characters.
        password = "Aa1!" + "é" * 3 + "x" * 62
        assert len(password.encode("utf-8")) == MAX_PASSWORD_BYTES
        validate_password_strength(password)
        manager = make_manager()
        manager.create_user(UserCreate(username="alice", password=password))
        assert manager.authenticate("alice", password) is not None
        # bcrypt reads all 72 bytes: changing the last one is a wrong password.
        assert manager.authenticate("alice", password[:-1] + "y") is None

    def test_non_ascii_letters_do_not_count_as_upper_or_lower_case(self):
        with pytest.raises(ValueError) as excinfo:
            validate_password_strength("ÀÉÎÕÜàéîõü1!")
        message = str(excinfo.value)
        assert "an uppercase letter" in message
        assert "a lowercase letter" in message
        assert "digit" not in message

    def test_a_space_is_not_a_special_character(self):
        with pytest.raises(ValueError, match="a special character"):
            validate_password_strength("Abcdefgh1 xyz")


class TestUsernames:
    def test_non_ascii_username_round_trips(self):
        manager = make_manager()
        created = manager.create_user(UserCreate(username="Ünïcødé-日本", password=STRONG))
        found = manager.get_by_username("Ünïcødé-日本")
        assert found is not None and found.id == created.id
        assert manager.authenticate("Ünïcødé-日本", STRONG) is not None
        assert manager.get_by_username("Unicode-日本") is None

    def test_usernames_differing_only_in_case_are_distinct_accounts(self):
        manager = make_manager()
        lower = manager.create_user(UserCreate(username="alice", password=STRONG))
        upper = manager.create_user(UserCreate(username="Alice", password=STRONG2))
        assert lower.id != upper.id
        assert manager.authenticate("ALICE", STRONG) is None
        alice = manager.authenticate("Alice", STRONG2)
        assert alice is not None and alice.id == upper.id
        assert manager.authenticate("Alice", STRONG) is None


class TestRefusedPasswordChange:
    def test_new_password_over_72_bytes_raises_and_keeps_the_old_one(self):
        manager = make_manager()
        user = manager.create_user(UserCreate(username="alice", password=STRONG))
        with pytest.raises(ValueError, match="at most 72 bytes"):
            manager.change_password(user.id, STRONG, "Aa1!" + "x" * 69)
        assert manager.authenticate("alice", STRONG) is not None

    def test_change_leaves_other_users_password_hashes_alone(self):
        manager = make_manager()
        alice = manager.create_user(UserCreate(username="alice", password=STRONG))
        manager.create_user(UserCreate(username="bob", password=STRONG))
        bob_before = manager.get_by_username("bob")
        assert bob_before is not None
        assert manager.change_password(alice.id, STRONG, STRONG2) is True
        bob_after = manager.get_by_username("bob")
        assert bob_after is not None
        assert bob_after.password_hash == bob_before.password_hash
        assert manager.authenticate("bob", STRONG) is not None


class TestTimestamps:
    def test_create_stamps_created_and_updated_with_the_current_utc_time(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        manager = make_manager()
        response = manager.create_user(UserCreate(username="alice", password=STRONG))
        assert response.created_at == FROZEN
        user = manager.get_by_username("alice")
        assert user is not None
        assert user.created_at == FROZEN
        assert user.updated_at == FROZEN

    def test_role_change_moves_updated_at_but_not_created_at(self, monkeypatch):
        freeze(monkeypatch, FROZEN)
        manager = make_manager()
        created = manager.create_user(UserCreate(username="alice", password=STRONG))
        freeze(monkeypatch, FROZEN + timedelta(hours=1))
        assert manager.update_role(created.id, Role.READ_WRITE) is True
        user = manager.get_by_id(created.id)
        assert user is not None
        assert user.created_at == FROZEN
        assert user.updated_at == FROZEN + timedelta(hours=1)

    def test_list_users_is_ordered_by_creation_time_not_insertion_or_name(self, monkeypatch):
        manager = make_manager()
        freeze(monkeypatch, FROZEN + timedelta(minutes=10))
        manager.create_user(UserCreate(username="amy", password=STRONG))
        freeze(monkeypatch, FROZEN)
        manager.create_user(UserCreate(username="zed", password=STRONG))
        assert [u.username for u in manager.list_users()] == ["zed", "amy"]
