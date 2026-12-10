"""Two password changes with the same current password do not both succeed (eDB#403).

change_password() verified the current password, hashed the new one (bcrypt,
slow enough for another change to run meanwhile), then wrote it with an
unconditional UPDATE. A second change that had verified the same current
password overwrote the first and still reported success. Two managers on two
engines here stand in for two requests.
"""

import threading

import pytest

from edb.auth.models import Role, UserCreate
from edb.auth.users import USERS_TABLE, UserManager
from edb.core.engine import StorageEngine

OLD = "Old-Password-1"


@pytest.fixture
def user(tmp_path):
    path = str(tmp_path / "users.db")
    manager = UserManager(StorageEngine(path))
    created = manager.create_user(UserCreate(username="alice", password=OLD, role=Role.READ_ONLY))
    return path, created.id


def test_a_change_overtaken_while_hashing_is_not_written(user):
    path, user_id = user
    first = UserManager(StorageEngine(path))
    second = UserManager(StorageEngine(path))
    real_hash = first._hash_password
    second_result = []

    def hash_while_another_change_completes(password):
        # The first change has verified the old password; another change with
        # the same old password completes before the first one writes.
        second_result.append(second.change_password(user_id, OLD, "Second-New-Pw-3"))
        return real_hash(password)

    first._hash_password = hash_while_another_change_completes  # type: ignore[method-assign]
    assert first.change_password(user_id, OLD, "First-New-Pw-2") is False
    assert second_result == [True]
    # The change that completed stands; the overtaken one wrote nothing.
    assert first.authenticate("alice", "Second-New-Pw-3") is not None
    assert first.authenticate("alice", "First-New-Pw-2") is None


def test_of_several_changes_at_once_one_succeeds(user):
    path, user_id = user
    start = threading.Barrier(4)
    results: dict[str, bool] = {}
    errors = []

    def change(n):
        manager = UserManager(StorageEngine(path))
        start.wait()
        try:
            results[f"New-Password-{n}x"] = manager.change_password(
                user_id, OLD, f"New-Password-{n}x"
            )
        except Exception as e:  # reported below, rather than as a missing result
            errors.append(e)

    threads = [threading.Thread(target=change, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60.0)

    assert errors == []
    winners = [password for password, ok in results.items() if ok]
    assert len(winners) == 1
    manager = UserManager(StorageEngine(path))
    # The one change reported as successful is the password now in force.
    assert manager.authenticate("alice", winners[0]) is not None


def test_a_change_after_another_completed_needs_the_new_password(user):
    path, user_id = user
    manager = UserManager(StorageEngine(path))
    assert manager.change_password(user_id, OLD, "Changed-Pw-22") is True
    assert manager.change_password(user_id, OLD, "Changed-Pw-33") is False
    assert manager.change_password(user_id, "Changed-Pw-22", "Changed-Pw-33") is True
    assert manager.authenticate("alice", "Changed-Pw-33") is not None


def test_a_change_overtaken_by_the_same_password_goes_ahead(user):
    # The other change set the password it already had. bcrypt salts every hash,
    # so the stored hash differs, but the password given here is still current.
    path, user_id = user
    first = UserManager(StorageEngine(path))
    second = UserManager(StorageEngine(path))
    real_hash = first._hash_password
    second_result = []

    def hash_while_the_same_password_is_set(password):
        second_result.append(second.change_password(user_id, OLD, OLD))
        return real_hash(password)

    first._hash_password = hash_while_the_same_password_is_set  # type: ignore[method-assign]
    assert first.change_password(user_id, OLD, "First-New-Pw-2") is True
    assert second_result == [True]
    assert first.authenticate("alice", "First-New-Pw-2") is not None
    assert first.authenticate("alice", OLD) is None


def test_a_change_overtaken_every_time_gives_up(user):
    path, user_id = user
    first = UserManager(StorageEngine(path))
    second = UserManager(StorageEngine(path))
    real_execute = first._engine.execute
    attempts = []

    def execute_after_the_same_password_is_set(sql, *args, **kwargs):
        if sql.startswith(f'UPDATE "{USERS_TABLE}" SET password_hash'):
            attempts.append(sql)
            assert second.change_password(user_id, OLD, OLD)
        return real_execute(sql, *args, **kwargs)

    first._engine.execute = execute_after_the_same_password_is_set  # type: ignore[method-assign]
    assert first.change_password(user_id, OLD, "First-New-Pw-2") is False
    assert len(attempts) == 3
    assert first.authenticate("alice", OLD) is not None
