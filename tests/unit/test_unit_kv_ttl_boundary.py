"""KeyValueStore TTL at and around the expiry instant.

Every reader -- get(), exists(), get_many(), list_keys(), count() -- and
prune_expired() must agree on whether a key is live. get(), exists() and
get_many() treat a key as expired once the clock is strictly past its
expires_at; list_keys() and count() keep keys whose expires_at is at or after
now; prune_expired() deletes only keys whose expires_at is before now. At the
exact instant those all agree the key is still live, and one tick later they
all agree it is gone. The clock is the module's own time source, replaced
with a fake so no test sleeps or depends on wall-clock time.
"""

from __future__ import annotations

import types

import pytest

from edb.core import keyvalue
from edb.core.engine import StorageEngine
from edb.core.keyvalue import KeyValueStore


class FakeClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock(1000.0)
    # Replace the module's `time` name only, so nothing outside keyvalue.py
    # sees the fake clock.
    monkeypatch.setattr(keyvalue, "time", types.SimpleNamespace(time=fake.time))
    return fake


@pytest.fixture
def kv(clock: FakeClock) -> KeyValueStore:
    return KeyValueStore(StorageEngine(":memory:"))


def _stored_rows(kv: KeyValueStore) -> list[tuple[str, float | None]]:
    rows = kv._e.fetchall("SELECT key, expires_at FROM _kv ORDER BY key")
    return [(r["key"], r["expires_at"]) for r in rows]


def _live_views(kv: KeyValueStore, key: str) -> dict[str, object]:
    """What each reader says about `key`, read without deleting anything first."""
    return {
        "exists": kv.exists(key),
        "list_keys": key in kv.list_keys(),
        "count": kv.count(),
        "get_many": key in kv.get_many([key]),
        "get": kv.get(key),
    }


def test_set_with_ttl_stores_clock_plus_ttl(kv: KeyValueStore, clock: FakeClock) -> None:
    entry = kv.set("k", "v", ttl=5)
    assert entry.expires_at == 1005.0
    assert _stored_rows(kv) == [("k", 1005.0)]


def test_set_without_ttl_stores_no_expiry(kv: KeyValueStore) -> None:
    entry = kv.set("k", "v")
    assert entry.expires_at is None
    assert _stored_rows(kv) == [("k", None)]


def test_every_reader_sees_the_key_just_before_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "v", ttl=5)
    clock.now = 1004.5
    assert _live_views(kv, "k") == {
        "exists": True,
        "list_keys": True,
        "count": 1,
        "get_many": True,
        "get": "v",
    }


def test_every_reader_sees_the_key_at_the_exact_expiry_instant(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "v", ttl=5)
    clock.now = 1005.0
    assert _live_views(kv, "k") == {
        "exists": True,
        "list_keys": True,
        "count": 1,
        "get_many": True,
        "get": "v",
    }


def test_prune_expired_keeps_a_key_at_the_exact_expiry_instant(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "v", ttl=5)
    clock.now = 1005.0
    assert kv.prune_expired() == 0
    assert _stored_rows(kv) == [("k", 1005.0)]


def test_every_reader_hides_the_key_just_after_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "v", ttl=5)
    clock.now = 1005.25
    assert _live_views(kv, "k") == {
        "exists": False,
        "list_keys": False,
        "count": 0,
        "get_many": False,
        "get": None,
    }


def test_prune_expired_deletes_a_key_just_after_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "v", ttl=5)
    kv.set("forever", "v")
    clock.now = 1005.25
    assert kv.prune_expired() == 1
    assert _stored_rows(kv) == [("forever", None)]


def test_a_zero_ttl_is_live_at_its_own_instant_and_gone_after(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "v", ttl=0)
    assert kv.get("k") == "v"
    assert kv.list_keys() == ["k"]
    clock.now = 1000.5
    assert kv.get("k") is None
    assert kv.list_keys() == []
    assert _stored_rows(kv) == []


def test_a_fractional_ttl_expires_between_whole_seconds(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "v", ttl=0.5)
    clock.now = 1000.25
    assert kv.exists("k") is True
    clock.now = 1000.75
    assert kv.exists("k") is False


def test_a_key_without_ttl_survives_any_clock_advance(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "v")
    clock.now = 1e12
    assert kv.get("k") == "v"
    assert kv.count() == 1
    assert kv.prune_expired() == 0
