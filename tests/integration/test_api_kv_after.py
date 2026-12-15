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
    assert resp.json() == {
        "keys": ["k100", "k101", "k102"],
        "truncated": True,
        "next_after": "k102",
    }


def test_a_cursor_walk_over_http_returns_every_key_once(app_client, h, keys):
    seen, params = [], {"limit": 100}
    for _ in range(100):  # bounded, so a cursor that is ignored fails, not hangs
        page = app_client.get("/kv/keys", params=params, headers=h).json()["keys"]
        if not page:
            break
        seen.extend(page)
        params = {"limit": 100, "after": page[-1]}
    assert seen == keys


def test_without_after_the_keys_are_unchanged_and_the_page_says_more_follow(app_client, h, keys):
    # The call every existing client makes: the same keys as before, and the
    # two fields added with after.
    resp = app_client.get("/kv/keys", params={"limit": 2, "offset": 1}, headers=h)
    assert resp.json() == {"keys": ["k001", "k002"], "truncated": True, "next_after": "k002"}
    resp = app_client.get("/kv/keys", params={"offset": 249}, headers=h)
    assert resp.json() == {"keys": ["k249"], "truncated": False, "next_after": None}


def test_a_walk_ends_on_the_last_full_page_without_an_empty_request(app_client, h, keys):
    # 250 keys in pages of 50: the fifth page is full and is the last. With
    # truncated and next_after a client knows that without a sixth request,
    # which a bare page could not tell it (srpatcha, review of #365; #280).
    pages, params = [], {"limit": 50}
    for _ in range(10):
        body = app_client.get("/kv/keys", params=params, headers=h).json()
        pages.append(body["keys"])
        if not body["truncated"]:
            assert body["next_after"] is None
            break
        assert body["next_after"] == body["keys"][-1]
        params = {"limit": 50, "after": body["next_after"]}
    assert [len(p) for p in pages] == [50, 50, 50, 50, 50]
    assert [k for p in pages for k in p] == keys


def test_a_short_last_page_and_an_empty_store_are_not_truncated(app_client, h, keys):
    body = app_client.get("/kv/keys", params={"after": "k240", "limit": 50}, headers=h).json()
    assert body == {
        "keys": [f"k{i}" for i in range(241, 250)],
        "truncated": False,
        "next_after": None,
    }
    body = app_client.get("/kv/keys", params={"after": "z"}, headers=h).json()
    assert body == {"keys": [], "truncated": False, "next_after": None}
