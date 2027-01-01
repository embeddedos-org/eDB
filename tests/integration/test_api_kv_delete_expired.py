# SPDX-License-Identifier: MIT
"""DELETE /kv/{key} answers 404 for an expired key, as GET does, and audits nothing.

KeyValueStore.delete() returned True for an expired key, so the route answered
200 and wrote a kv_delete audit entry.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def db(app_client):
    return app_client.app.state.edb.database


def _kv_deletes(db):
    return [
        e
        for e in db.engine.fetchall("SELECT action FROM _edb_audit_log")
        if e["action"] == "kv_delete"
    ]


def test_delete_of_an_expired_key_is_404(app_client, h, db):
    assert app_client.put("/kv/e", json={"value": 1, "ttl": 60}, headers=h).status_code == 200
    db.engine.execute("UPDATE _kv SET expires_at = 1 WHERE key = 'e'")
    db.engine.commit()
    # No GET first: get() removes an expired row it reads, which would hide this.
    before = len(_kv_deletes(db))
    resp = app_client.delete("/kv/e", headers=h)
    assert resp.status_code == 404
    assert len(_kv_deletes(db)) == before
    assert app_client.get("/kv/e", headers=h).status_code == 404


def test_delete_of_a_live_key_is_200_then_404(app_client, h):
    assert app_client.put("/kv/live", json={"value": 1}, headers=h).status_code == 200
    assert app_client.delete("/kv/live", headers=h).status_code == 200
    assert app_client.delete("/kv/live", headers=h).status_code == 404
