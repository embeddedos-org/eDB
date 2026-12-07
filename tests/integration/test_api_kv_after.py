"""GET /kv/keys?after=... pages by cursor (eDB#281)."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def keys(app_client):
    kv = app_client.app.state.edb.database.kv
    kv.set_many({f"k{i:03d}": i for i in range(250)})
    return [f"k{i:03d}" for i in range(250)]


def test_after_lists_the_keys_after_the_cursor(app_client, h, keys):
    resp = app_client.get("/kv/keys", params={"after": "k099", "limit": 3}, headers=h)
    assert resp.status_code == 200
    assert resp.json() == {"keys": ["k100", "k101", "k102"]}


def test_a_cursor_walk_over_http_returns_every_key_once(app_client, h, keys):
    seen, params = [], {"limit": 100}
    for _ in range(100):  # bounded, so a cursor that is ignored fails, not hangs
        page = app_client.get("/kv/keys", params=params, headers=h).json()["keys"]
        if not page:
            break
        seen.extend(page)
        params = {"limit": 100, "after": page[-1]}
    assert seen == keys


def test_without_after_the_route_is_unchanged(app_client, h, keys):
    resp = app_client.get("/kv/keys", params={"limit": 2, "offset": 1}, headers=h)
    assert resp.json() == {"keys": ["k001", "k002"]}
