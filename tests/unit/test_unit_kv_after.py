"""KeyValueStore.list_keys(after=...): keyset paging (eDB#281).

An offset walk repeats or skips a key when others are written or expire
between pages; an `after` walk passes the last key of each page as the next
call's cursor, so it returns every key once, and each page is an index seek.
"""

import time

import pytest

from edb.core.engine import StorageEngine
from edb.core.keyvalue import KeyValueStore


@pytest.fixture
def kv():
    store = KeyValueStore(StorageEngine(":memory:"))
    store.set_many({f"k{i:03d}": i for i in range(250)})
    return store


def _walk(kv, limit, between=None, **kwargs):
    seen: list[str] = []
    page = kv.list_keys(limit=limit, **kwargs)
    for _ in range(100):  # bounded, so a cursor that is ignored fails, not hangs
        if not page:
            return seen
        seen.extend(page)
        if between:
            between(page)
        page = kv.list_keys(limit=limit, after=page[-1], **kwargs)
    raise AssertionError("the walk did not end: is `after` being ignored?")


def test_after_returns_only_the_keys_after_it(kv):
    assert kv.list_keys(limit=3, after="k099") == ["k100", "k101", "k102"]
    assert kv.list_keys(after="k247") == ["k248", "k249"]


def test_an_after_walk_returns_every_key_once(kv):
    assert _walk(kv, 100) == [f"k{i:03d}" for i in range(250)]


def test_an_after_walk_is_not_shifted_by_writes_and_deletes_behind_it(kv):
    # After each page, delete a key before the cursor and add one before it.
    # An offset walk would skip or repeat keys; the cursor walk does neither.
    def churn(page):
        kv.delete(page[0])
        kv.set("a" + page[-1], "behind the cursor")

    seen = _walk(kv, 50, between=churn)
    assert seen == [f"k{i:03d}" for i in range(250)]


def test_an_offset_walk_with_the_same_churn_skips_keys(kv):
    # The problem after= solves, pinned so the comparison above means something.
    seen, offset = [], 0
    for _ in range(100):
        page = kv.list_keys(limit=50, offset=offset)
        if not page:
            break
        seen.extend(page)
        kv.delete(page[0])
        offset += 50
    assert len(seen) < 250


def test_after_combines_with_prefix_and_offset(kv):
    assert kv.list_keys("k1", limit=2, after="k150") == ["k151", "k152"]
    assert kv.list_keys("k1", after="k199") == []
    assert kv.list_keys(limit=2, offset=1, after="k100") == ["k102", "k103"]


def test_after_past_every_key_returns_nothing(kv):
    assert kv.list_keys(after="z") == []


def test_after_skips_expired_keys(kv, monkeypatch):
    kv.set("k100", 1, ttl=10)
    # Read the store 60 s later instead of sleeping, so the result does not
    # depend on the clock or the scheduler.
    later = time.time() + 60
    monkeypatch.setattr("edb.core.keyvalue.time.time", lambda: later)
    assert kv.list_keys(limit=1, after="k099") == ["k101"]


def test_an_after_that_is_not_valid_unicode_is_refused(kv):
    with pytest.raises(ValueError, match="after must be valid Unicode text"):
        kv.list_keys(after="k\ud800")


@pytest.mark.parametrize("after", [1, b"k1", ["k1"]])
def test_an_after_that_is_not_a_str_is_refused(kv, after):
    with pytest.raises(TypeError, match="after must be a str"):
        kv.list_keys(after=after)
