"""Two reactivations of one user at the same time revoke its tokens once (eDB#375).

PUT /admin/users/{user_id}/activate read the user, revoked its tokens and then
reactivated it, each committed on its own. Two requests for the same inactive
user could both pass the read; the second then revoked the tokens of a login
made after the first had reactivated the user, and answered "already active".
The three steps are now one BEGIN IMMEDIATE transaction, so the second request
waits for the first and then sees the user active.
"""

import threading

from edb.api.routes.admin import reactivate_user
from edb.auth.models import Role, UserCreate

ADMIN = {"sub": "admin-id", "role": "admin"}


def test_a_second_reactivation_waits_and_revokes_nothing(app_client, monkeypatch):
    state = app_client.app.state.edb
    bob = state.user_manager.create_user(
        UserCreate(username="bob", password="Bob@123456789!x", role=Role.READ_WRITE)
    )
    state.user_manager.deactivate_user(bob.id)

    real_revoke = state.token_blacklist.revoke_all_for_user
    revoked = []
    first_is_revoking = threading.Event()
    let_first_finish = threading.Event()

    def revoke(user_id):
        revoked.append(user_id)
        if len(revoked) == 1:
            # Hold the first request here, inside its transaction, while the
            # second one starts.
            first_is_revoking.set()
            let_first_finish.wait(10)
        return real_revoke(user_id)

    monkeypatch.setattr(state.token_blacklist, "revoke_all_for_user", revoke)
    answers = {}

    def call(name):
        answers[name] = reactivate_user(bob.id, state, ADMIN)["message"]

    try:
        first = threading.Thread(target=call, args=("first",))
        first.start()
        assert first_is_revoking.wait(10)
        second = threading.Thread(target=call, args=("second",))
        second.start()
        # Give the second request time to reach the user check. Before the
        # fix it read the user as inactive here and went on to revoke; with
        # the fix it waits for the first one's lock however long this is.
        second.join(0.5)
        let_first_finish.set()
        first.join(10)
        second.join(10)
    finally:
        let_first_finish.set()

    assert answers == {
        "first": "User reactivated; they must log in again",
        "second": "User is already active",
    }
    assert revoked == [bob.id]
    assert state.user_manager.get_by_id(bob.id).is_active
