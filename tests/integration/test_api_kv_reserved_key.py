"""The KV key ``keys`` is reserved over HTTP (eDB#316).

GET /kv/keys is the key-listing route, so an entry stored under ``keys`` could
be written and deleted but never read back.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def kv(app_client):
    """The KeyValueStore behind the app, to check what was stored."""
    return app_client.app.state.edb.database.kv


def test_put_keys_is_refused_and_stores_nothing(app_client, h, kv):
    resp = app_client.put("/kv/keys", json={"value": "v"}, headers=h)
    assert resp.status_code == 409
    assert resp.json()["detail"] == "The key 'keys' is reserved: GET /kv/keys lists keys"
    assert not kv.exists("keys")
    assert app_client.get("/kv/keys", headers=h).json() == {
        "keys": [],
        "truncated": False,
        "next_after": None,
    }


def test_keys_below_it_and_the_listing_still_work(app_client, h):
    assert app_client.put("/kv/keys/a", json={"value": "v"}, headers=h).status_code == 200
    assert app_client.get("/kv/keys/a", headers=h).json() == {"key": "keys/a", "value": "v"}
    assert app_client.get("/kv/keys", headers=h).json() == {
        "keys": ["keys/a"],
        "truncated": False,
        "next_after": None,
    }


def test_an_entry_stored_before_can_still_be_deleted(app_client, h, kv):
    # Written before the key was reserved, or through Python or eBot.
    kv.set("keys", "old")
    assert app_client.delete("/kv/keys", headers=h).json() == {"deleted": True}
    assert not kv.exists("keys")
