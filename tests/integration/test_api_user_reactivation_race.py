"""Reactivating a user is one transaction (eDB#375).

PUT /admin/users/{user_id}/activate read the user, revoked its tokens and then
reactivated it, each committed on its own. Two requests for the same inactive
user could both pass the read; the second then revoked the tokens of a login
made after the first had reactivated the user, and answered "already active".
The revocation and the reactivation are now one BEGIN IMMEDIATE transaction
with the user checked again under the lock, so the second request waits for
the first and then sees the user active. A failure inside the transaction
leaves neither write behind.
"""

import sqlite3
import threading

import pytest

from edb.auth.models import Role, UserCreate
from edb.auth.token_blacklist import BLACKLIST_TABLE


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def bob(app_client):
    state = app_client.app.state.edb
    created = state.user_manager.create_user(
        UserCreate(username="bob", password="Bob@123456789!x", role=Role.READ_WRITE)
    )
    state.user_manager.deactivate_user(created.id)
    return created


def _cutoffs(state, user_id):
    rows = state.database.engine.execute(
        f'SELECT revoked_at FROM "{BLACKLIST_TABLE}" WHERE user_id = ?', (user_id,)
    ).fetchall()
    return [row[0] for row in rows]


def test_a_second_reactivation_waits_and_revokes_nothing(app_client, h, bob, monkeypatch):
    state = app_client.app.state.edb
    real_revoke = state.token_blacklist.revoke_all_for_user
    real_get = state.user_manager.get_by_id
    revoked = []
    first_is_revoking = threading.Event()
    second_has_checked = threading.Event()
    let_first_finish = threading.Event()

    def revoke(user_id):
        revoked.append(user_id)
        if len(revoked) == 1:
            # Hold the first request here, inside its transaction, until the
            # second one has read the user.
            first_is_revoking.set()
            let_first_finish.wait(10)
        return real_revoke(user_id)

    def get_by_id(user_id):
        found = real_get(user_id)
        if first_is_revoking.is_set():
            # The second request's first read of the user: it sees the user
            # inactive, as the first one has not committed.
            second_has_checked.set()
        return found

    monkeypatch.setattr(state.token_blacklist, "revoke_all_for_user", revoke)
    monkeypatch.setattr(state.user_manager, "get_by_id", get_by_id)
    answers = {}

    def put(name):
        resp = app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
        answers[name] = (resp.status_code, resp.json()["message"])

    first = threading.Thread(target=put, args=("first",))
    second = threading.Thread(target=put, args=("second",))
    try:
        first.start()
        assert first_is_revoking.wait(10)
        second.start()
        # No timing: the first request is released only once the second has
        # read the user. Before the fix the second went on to revoke from
        # there; now it waits for the first one's write lock.
        assert second_has_checked.wait(10)
    finally:
        let_first_finish.set()
        first.join(10)
        second.join(10)

    assert answers == {
        "first": (200, "User reactivated; they must log in again"),
        "second": (200, "User is already active"),
    }
    assert revoked == [bob.id]
    assert state.user_manager.get_by_id(bob.id).is_active


def test_a_failure_after_the_revocation_leaves_neither_write(app_client, h, bob, monkeypatch):
    state = app_client.app.state.edb

    def broken(user_id):
        raise RuntimeError("the reactivation failed")

    monkeypatch.setattr(state.user_manager, "reactivate_user", broken)
    with pytest.raises(RuntimeError, match="the reactivation failed"):
        app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
    # The cutoff written before the failure was rolled back with it.
    assert _cutoffs(state, bob.id) == []
    assert not state.user_manager.get_by_id(bob.id).is_active
    assert not state.database.engine.conn.in_transaction


def test_a_transaction_sqlite_rolled_back_during_the_revocation_is_not_reactivated(
    app_client, h, bob, monkeypatch
):
    # Some SQLite errors (a full disk, an I/O error) roll back the whole
    # transaction, and revoke_all_for_user() logs a failure while pruning and
    # returns. Reactivating then would commit is_active on its own, without
    # the cutoff. Simulated by rolling back right after the revocation.
    state = app_client.app.state.edb
    real_revoke = state.token_blacklist.revoke_all_for_user

    def revoke_then_lose_the_transaction(user_id):
        result = real_revoke(user_id)
        state.database.engine.conn.execute("ROLLBACK")
        return result

    monkeypatch.setattr(
        state.token_blacklist, "revoke_all_for_user", revoke_then_lose_the_transaction
    )
    with pytest.raises(sqlite3.OperationalError, match="was not reactivated"):
        app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
    assert _cutoffs(state, bob.id) == []
    assert not state.user_manager.get_by_id(bob.id).is_active


def test_a_user_who_is_already_active_is_answered_without_the_write_lock(
    app_client, h, bob, monkeypatch
):
    # A request that changes nothing does not wait for the lock, so another
    # writer holding it cannot turn an "already active" into a lock error.
    state = app_client.app.state.edb
    state.user_manager.reactivate_user(bob.id)
    real_execute = state.database.engine.execute

    def execute(sql, params=()):
        assert not sql.startswith("BEGIN"), "a no-op request opened a transaction"
        return real_execute(sql, params)

    monkeypatch.setattr(state.database.engine, "execute", execute)
    resp = app_client.put(f"/admin/users/{bob.id}/activate", headers=h)
    assert resp.json()["message"] == "User is already active"
    assert app_client.put("/admin/users/no-such-id/activate", headers=h).status_code == 404


def _reactivate_inside_a_transaction(state, user_id):
    # Not reachable over HTTP, where no transaction is open, so the handler is
    # called directly: inside Database.transaction() it must not BEGIN again.
    from edb.api.routes.admin import reactivate_user

    answer = reactivate_user(user_id, state, {"sub": "admin-id"})
    assert answer == {"message": "User reactivated; they must log in again"}


def test_inside_a_callers_transaction_the_route_commits_with_it(app_client, bob):
    state = app_client.app.state.edb
    with state.database.transaction():
        _reactivate_inside_a_transaction(state, bob.id)
    assert state.user_manager.get_by_id(bob.id).is_active
    assert len(_cutoffs(state, bob.id)) == 1


def test_inside_a_callers_transaction_a_rollback_discards_both_writes(app_client, bob):
    state = app_client.app.state.edb
    with pytest.raises(RuntimeError, match="the caller rolls back"), state.database.transaction():
        _reactivate_inside_a_transaction(state, bob.id)
        raise RuntimeError("the caller rolls back")
    assert not state.user_manager.get_by_id(bob.id).is_active
    assert _cutoffs(state, bob.id) == []
