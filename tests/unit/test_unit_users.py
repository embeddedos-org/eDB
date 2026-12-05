# SPDX-License-Identifier: MIT
"""Unit tests for the user manager (issue #88 coverage drive).

Covers edb/auth/users.py — measured at 61.79% by the unit suite
before this file: password-strength policy, user creation
(duplicate / weak-password / skip-check paths), authentication
(success, unknown, wrong password, deactivated), lookups, listing,
role updates, deactivation, the ensure-admin bootstrap (both
branches), and password changes.
"""

import logging
import sqlite3

import pytest

from edb.auth.models import Role, UserCreate
from edb.auth.users import (
    MIN_PASSWORD_LENGTH,
    LastAdminError,
    UserManager,
    validate_password_strength,
)
from edb.core.engine import StorageEngine

STRONG = "Str0ng!Passw0rd"
STRONG2 = "An0ther!Str0ng"


def make_manager() -> UserManager:
    return UserManager(StorageEngine(":memory:"))


def make_user(manager: UserManager, username: str = "alice", password: str = STRONG, **kw):
    return manager.create_user(UserCreate(username=username, password=password, **kw))


class TestValidatePasswordStrength:
    def test_strong_password_passes(self):
        validate_password_strength(STRONG)

    def test_too_short_raises(self):
        with pytest.raises(ValueError, match="at least"):
            validate_password_strength("Aa1!short")

    def test_missing_uppercase_raises(self):
        with pytest.raises(ValueError, match="uppercase"):
            validate_password_strength("str0ng!passw0rd")

    def test_missing_lowercase_raises(self):
        with pytest.raises(ValueError, match="lowercase"):
            validate_password_strength("STR0NG!PASSW0RD")

    def test_missing_digit_raises(self):
        with pytest.raises(ValueError, match="digit"):
            validate_password_strength("Strong!Password")

    def test_missing_special_raises(self):
        with pytest.raises(ValueError, match="special"):
            validate_password_strength("Str0ngPassw0rdX")

    def test_multiple_weaknesses_are_all_named(self):
        with pytest.raises(ValueError) as excinfo:
            validate_password_strength("weak")
        message = str(excinfo.value)
        assert "uppercase" in message
        assert "digit" in message
        assert "special" in message
        assert str(MIN_PASSWORD_LENGTH) in message

    def test_over_72_bytes_raises_a_clear_message(self):
        # 70 characters, but "é" is 2 bytes in UTF-8, so this is 73 bytes.
        with pytest.raises(ValueError, match="at most 72 bytes"):
            validate_password_strength("Aa1!" + "é" * 3 + "x" * 63)


class TestCreateUser:
    def test_create_returns_response_and_persists(self):
        manager = make_manager()
        resp = make_user(manager, role=Role.READ_WRITE)
        assert resp.username == "alice"
        assert resp.role is Role.READ_WRITE
        assert resp.is_active is True
        assert resp.id
        stored = manager.get_by_username("alice")
        assert stored is not None
        assert stored.id == resp.id
        assert stored.password_hash != STRONG
        assert stored.password_hash.startswith("$2")

    def test_default_role_is_read_only(self):
        manager = make_manager()
        assert make_user(manager).role is Role.READ_ONLY

    def test_duplicate_username_raises(self):
        manager = make_manager()
        make_user(manager)
        with pytest.raises(ValueError, match="already exists"):
            make_user(manager)

    def test_username_taken_after_the_check_raises_the_same_error(self, monkeypatch, caplog):
        # Another request can create the name between the check and the INSERT
        # (bcrypt runs in between); the UNIQUE constraint must then give the
        # same "already exists" error, not sqlite3.IntegrityError (eDB#311).
        m = make_manager()
        make_user(m)
        real_get_by_username = m.get_by_username
        calls = []

        def misses_the_first_time(username):
            calls.append(username)
            return None if len(calls) == 1 else real_get_by_username(username)

        monkeypatch.setattr(m, "get_by_username", misses_the_first_time)
        with (
            caplog.at_level(logging.INFO, logger="edb.auth.users"),
            pytest.raises(ValueError, match="already exists") as exc,
        ):
            make_user(m)
        # The constraint error stays attached, and the race is logged.
        assert isinstance(exc.value.__cause__, sqlite3.IntegrityError)
        assert "between the check and the insert" in caplog.text
        assert [u.username for u in m.list_users()] == ["alice"]

    def test_a_username_with_a_newline_is_logged_on_one_line(self, monkeypatch, caplog):
        # Registration needs no login, so the username in the log line is
        # anonymous input; a newline in it must not start a forged record.
        name = "bob\nINFO edb.auth.users Admin 'root' created."
        m = make_manager()
        make_user(m, username=name)
        real_get_by_username = m.get_by_username
        calls = []

        def misses_the_first_time(username):
            calls.append(username)
            return None if len(calls) == 1 else real_get_by_username(username)

        monkeypatch.setattr(m, "get_by_username", misses_the_first_time)
        with (
            caplog.at_level(logging.INFO, logger="edb.auth.users"),
            pytest.raises(ValueError, match="already exists"),
        ):
            make_user(m, username=name)
        [message] = [
            r.getMessage() for r in caplog.records if "between the check" in r.getMessage()
        ]
        assert "\n" not in message
        assert repr(name) in message

    def test_another_constraint_failure_keeps_its_own_error(self, monkeypatch):
        # Only a taken username becomes "already exists"; any other
        # IntegrityError from the INSERT is raised as it is.
        m = make_manager()
        real_execute = m._engine.execute

        def execute(sql, params=()):
            if sql.lstrip().startswith("INSERT INTO"):
                raise sqlite3.IntegrityError("NOT NULL constraint failed: _edb_users.role")
            return real_execute(sql, params)

        monkeypatch.setattr(m._engine, "execute", execute)
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            make_user(m)
        monkeypatch.undo()
        assert m.list_users() == []

    def test_weak_password_rejected(self):
        manager = make_manager()
        with pytest.raises(ValueError, match="too weak"):
            make_user(manager, password="weakpass")

    def test_skip_password_check_allows_weak_password(self):
        manager = make_manager()
        resp = manager.create_user(
            UserCreate(username="bob", password="weakpass"), skip_password_check=True
        )
        assert resp.username == "bob"
        assert manager.authenticate("bob", "weakpass") is not None


def count_password_checks(manager: UserManager, monkeypatch) -> list[str]:
    """Record every bcrypt check authenticate() makes, while still running it."""
    calls: list[str] = []
    real_verify = manager._verify_password

    def spy(password: str, password_hash: str) -> bool:
        calls.append(password_hash)
        return real_verify(password, password_hash)

    monkeypatch.setattr(manager, "_verify_password", spy)
    return calls


class TestAuthenticate:
    def test_success_returns_user(self):
        manager = make_manager()
        make_user(manager)
        user = manager.authenticate("alice", STRONG)
        assert user is not None
        assert user.username == "alice"

    def test_unknown_user_returns_none(self):
        assert make_manager().authenticate("ghost", STRONG) is None

    def test_wrong_password_returns_none(self):
        manager = make_manager()
        make_user(manager)
        assert manager.authenticate("alice", STRONG2) is None

    def test_deactivated_user_returns_none(self):
        manager = make_manager()
        resp = make_user(manager)
        assert manager.deactivate_user(resp.id) is True
        assert manager.authenticate("alice", STRONG) is None

    def test_unknown_user_still_checks_a_password(self, monkeypatch):
        manager = make_manager()
        calls = count_password_checks(manager, monkeypatch)
        assert manager.authenticate("ghost", STRONG) is None
        assert len(calls) == 1

    def test_password_over_72_bytes_fails_login_instead_of_raising(self):
        manager = make_manager()
        make_user(manager)
        too_long = "A" * 73
        assert manager.authenticate("alice", too_long) is None
        assert manager.authenticate("ghost", too_long) is None

    def test_deactivated_user_still_checks_a_password(self, monkeypatch):
        manager = make_manager()
        resp = make_user(manager)
        manager.deactivate_user(resp.id)
        calls = count_password_checks(manager, monkeypatch)
        assert manager.authenticate("alice", STRONG) is None
        assert len(calls) == 1


class TestLookupsAndList:
    def test_get_by_id_found_and_missing(self):
        manager = make_manager()
        resp = make_user(manager)
        found = manager.get_by_id(resp.id)
        assert found is not None
        assert found.username == "alice"
        assert manager.get_by_id("no-such-id") is None

    def test_get_by_username_missing(self):
        assert make_manager().get_by_username("ghost") is None

    def test_list_users_empty_then_populated(self):
        manager = make_manager()
        assert manager.list_users() == []
        make_user(manager, "alice")
        make_user(manager, "bob")
        users = manager.list_users()
        assert [u.username for u in users] == ["alice", "bob"]
        assert all(not hasattr(u, "password_hash") for u in users)


class TestUpdateRoleAndDeactivate:
    def test_update_role_existing(self):
        manager = make_manager()
        resp = make_user(manager)
        assert manager.update_role(resp.id, Role.ADMIN) is True
        stored = manager.get_by_id(resp.id)
        assert stored is not None
        assert stored.role is Role.ADMIN

    def test_update_role_missing_returns_false(self):
        assert make_manager().update_role("no-such-id", Role.ADMIN) is False
        # A non-admin role takes the last-admin path; a missing id is still a 404.
        assert make_manager().update_role("no-such-id", Role.READ_ONLY) is False

    def test_deactivate_missing_returns_false(self):
        assert make_manager().deactivate_user("no-such-id") is False

    def test_reactivate_a_deactivated_user(self):
        manager = make_manager()
        make_user(manager, "root", role=Role.ADMIN)
        bob = make_user(manager, "bob")
        assert manager.deactivate_user(bob.id) is True
        assert manager.reactivate_user(bob.id) is True
        stored = manager.get_by_id(bob.id)
        assert stored is not None
        assert stored.is_active
        assert manager.authenticate("bob", STRONG) is not None

    def test_reactivate_an_active_or_missing_user_returns_false(self):
        manager = make_manager()
        bob = make_user(manager, "bob")
        assert manager.reactivate_user(bob.id) is False
        assert manager.reactivate_user("no-such-id") is False


class TestLastActiveAdmin:
    # Two admins demoting (or deactivating) each other at the same moment both
    # pass the routes' "not yourself" checks; the write itself must refuse to
    # remove the last active admin. Sequential calls give the same interleaving.
    def test_the_second_of_two_admins_cannot_be_demoted(self):
        manager = make_manager()
        alice = make_user(manager, "alice", role=Role.ADMIN)
        bob = make_user(manager, "bob", role=Role.ADMIN)
        assert manager.update_role(alice.id, Role.READ_ONLY) is True
        with pytest.raises(LastAdminError, match="last active admin"):
            manager.update_role(bob.id, Role.READ_ONLY)
        stored = manager.get_by_id(bob.id)
        assert stored is not None
        assert stored.role is Role.ADMIN

    def test_the_second_of_two_admins_cannot_be_deactivated(self):
        manager = make_manager()
        alice = make_user(manager, "alice", role=Role.ADMIN)
        bob = make_user(manager, "bob", role=Role.ADMIN)
        assert manager.deactivate_user(alice.id) is True
        with pytest.raises(LastAdminError, match="last active admin"):
            manager.deactivate_user(bob.id)
        stored = manager.get_by_id(bob.id)
        assert stored is not None
        assert stored.is_active

    def test_demoting_one_admin_then_deactivating_the_other_is_refused(self):
        manager = make_manager()
        alice = make_user(manager, "alice", role=Role.ADMIN)
        bob = make_user(manager, "bob", role=Role.ADMIN)
        assert manager.update_role(alice.id, Role.READ_WRITE) is True
        with pytest.raises(LastAdminError):
            manager.deactivate_user(bob.id)

    def test_a_deactivated_admin_does_not_count(self):
        manager = make_manager()
        alice = make_user(manager, "alice", role=Role.ADMIN)
        bob = make_user(manager, "bob", role=Role.ADMIN)
        assert manager.deactivate_user(alice.id) is True
        with pytest.raises(LastAdminError):
            manager.update_role(bob.id, Role.READ_ONLY)

    def test_non_admins_and_inactive_admins_are_unaffected(self):
        manager = make_manager()
        make_user(manager, "root", role=Role.ADMIN)
        carol = make_user(manager, "carol")
        old = make_user(manager, "old", role=Role.ADMIN)
        assert manager.deactivate_user(old.id) is True
        # root is now the last active admin; nothing below touches it.
        assert manager.update_role(carol.id, Role.READ_WRITE) is True
        assert manager.deactivate_user(carol.id) is True
        assert manager.update_role(old.id, Role.READ_ONLY) is True
        assert manager.deactivate_user(old.id) is True

    def test_the_last_admin_can_still_be_given_the_admin_role(self):
        manager = make_manager()
        root = make_user(manager, "root", role=Role.ADMIN)
        assert manager.update_role(root.id, Role.ADMIN) is True


class TestEnsureAdminExists:
    def test_creates_admin_when_none_exist(self):
        manager = make_manager()
        manager.ensure_admin_exists("root", STRONG)
        admin = manager.get_by_username("root")
        assert admin is not None
        assert admin.role is Role.ADMIN
        assert manager.authenticate("root", STRONG) is not None

    def test_second_call_does_not_create_another_admin(self):
        manager = make_manager()
        manager.ensure_admin_exists("root", STRONG)
        manager.ensure_admin_exists("other", STRONG2)
        assert manager.get_by_username("other") is None
        assert len(manager.list_users()) == 1

    def test_creates_admin_when_the_only_admin_is_deactivated(self):
        # A deactivated admin cannot log in, so it must not block recovery.
        # deactivate_user() now refuses the last active admin, but a database
        # written by an earlier version can already be in this state.
        engine = StorageEngine(":memory:")
        manager = UserManager(engine)
        manager.ensure_admin_exists("root", STRONG)
        engine.execute('UPDATE "_edb_users" SET is_active = 0')
        engine.commit()
        assert manager.ensure_admin_exists("rescue", STRONG2) is True
        rescue = manager.get_by_username("rescue")
        assert rescue is not None
        assert rescue.role is Role.ADMIN

    def test_reports_whether_it_created_the_admin(self):
        manager = make_manager()
        assert manager.ensure_admin_exists("root", STRONG) is True
        assert manager.ensure_admin_exists("other", STRONG2) is False

    def test_weak_admin_password_rejected(self):
        manager = make_manager()
        with pytest.raises(ValueError, match="too weak"):
            manager.ensure_admin_exists("root", "weakpass")
        assert manager.list_users() == []


class TestChangePassword:
    def test_unknown_user_returns_false(self):
        assert make_manager().change_password("no-such-id", STRONG, STRONG2) is False

    def test_wrong_current_password_returns_false(self):
        manager = make_manager()
        resp = make_user(manager)
        assert manager.change_password(resp.id, STRONG2, "N3w!Str0ngPass") is False

    def test_weak_new_password_raises(self):
        manager = make_manager()
        resp = make_user(manager)
        with pytest.raises(ValueError, match="too weak"):
            manager.change_password(resp.id, STRONG, "weakpass")

    def test_success_rotates_the_password(self):
        manager = make_manager()
        resp = make_user(manager)
        assert manager.change_password(resp.id, STRONG, STRONG2) is True
        assert manager.authenticate("alice", STRONG) is None
        assert manager.authenticate("alice", STRONG2) is not None


class TestHashing:
    def test_hash_verify_round_trip(self):
        manager = make_manager()
        digest = manager._hash_password(STRONG)
        assert manager._verify_password(STRONG, digest) is True
        assert manager._verify_password(STRONG2, digest) is False

    def test_same_password_hashes_differently_each_time(self):
        manager = make_manager()
        assert manager._hash_password(STRONG) != manager._hash_password(STRONG)
