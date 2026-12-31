"""GET /admin/audit?user_id= returns that user's entries."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_filter(app_client, h):
    audit = app_client.app.state.edb.audit
    for user, kind in (("u1", "query"), ("u2", "query"), ("u1", "auth")):
        audit.log(event_type=kind, action="a", user_id=user)

    def users(query):
        logs = app_client.get(f"/admin/audit?{query}", headers=h).json()["logs"]
        return [(e["user_id"], e["event_type"]) for e in logs]

    assert users("user_id=u1") == [("u1", "auth"), ("u1", "query")]
    assert users("user_id=u1&event_type=query") == [("u1", "query")]
    assert users("user_id=u1&limit=1&offset=1") == [("u1", "query")]
    assert users("user_id=nobody") == []
    assert len(users("limit=100")) > 3
