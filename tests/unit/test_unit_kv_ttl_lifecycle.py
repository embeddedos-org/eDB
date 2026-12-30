"""KeyValueStore TTL across a key's life: overwrite, batch writes, cleanup.

Covers how a TTL changes when a key is written again, that set_many() gives
every key one shared expiry, and what get_many(), list_keys() and
prune_expired() do as the clock moves past a mix of expiries. The clock is the
module's own time source, replaced with a fake so no test sleeps or depends on
wall-clock time.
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


def _stored(kv: KeyValueStore) -> dict[str, float | None]:
    """Every row in the table, expired or not, as key -> expires_at."""
    rows = kv._e.fetchall("SELECT key, expires_at FROM _kv")
    return {r["key"]: r["expires_at"] for r in rows}


def test_rewriting_without_ttl_removes_the_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "old", ttl=5)
    kv.set("k", "new")
    clock.now = 2000.0
    assert kv.get("k") == "new"
    assert _stored(kv) == {"k": None}


def test_rewriting_with_ttl_adds_an_expiry_to_a_permanent_key(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "old")
    kv.set("k", "new", ttl=5)
    clock.now = 1006.0
    assert kv.exists("k") is False
    assert kv.get("k") is None


def test_rewriting_restarts_the_ttl_from_the_current_clock(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("k", "v1", ttl=10)
    clock.now = 1008.0
    kv.set("k", "v2", ttl=10)
    # Past the first expiry (1010) but before the second (1018).
    clock.now = 1015.0
    assert kv.get("k") == "v2"
    clock.now = 1018.5
    assert kv.get("k") is None


def test_rewriting_an_expired_key_brings_it_back(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("k", "old", ttl=1)
    clock.now = 1005.0
    assert kv.exists("k") is False
    kv.set("k", "new", ttl=1)
    assert kv.get("k") == "new"
    assert kv.list_keys() == ["k"]


def test_set_many_gives_every_key_the_same_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    entries = kv.set_many({"a": 1, "b": 2, "c": 3}, ttl=30)
    assert [e.expires_at for e in entries] == [1030.0, 1030.0, 1030.0]
    assert _stored(kv) == {"a": 1030.0, "b": 1030.0, "c": 1030.0}
    clock.now = 1030.5
    assert kv.count() == 0
    assert kv.get_many(["a", "b", "c"]) == {}


def test_set_many_without_ttl_clears_an_earlier_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("a", 0, ttl=5)
    kv.set_many({"a": 1, "b": 2})
    clock.now = 2000.0
    assert kv.get_many(["a", "b"]) == {"a": 1, "b": 2}
    assert _stored(kv) == {"a": None, "b": None}


def test_get_many_returns_live_keys_and_deletes_only_expired_ones(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("short", 1, ttl=5)
    kv.set("long", 2, ttl=50)
    kv.set("forever", 3)
    kv.set("untouched_expired", 4, ttl=5)
    clock.now = 1010.0
    assert kv.get_many(["short", "long", "forever"]) == {"long": 2, "forever": 3}
    # Only the expired key that was asked for is cleaned up.
    assert _stored(kv) == {"long": 1050.0, "forever": None, "untouched_expired": 1005.0}


def test_list_keys_pages_shrink_as_keys_expire(kv: KeyValueStore, clock: FakeClock) -> None:
    for i, key in enumerate(["k1", "k2", "k3", "k4", "k5"], start=1):
        kv.set(key, i, ttl=i * 10)
    assert kv.list_keys(limit=2, offset=0) == ["k1", "k2"]
    clock.now = 1025.0  # k1 (1010) and k2 (1020) are gone
    assert kv.list_keys(limit=2, offset=0) == ["k3", "k4"]
    assert kv.list_keys(limit=2, offset=2) == ["k5"]
    assert kv.list_keys("k", limit=10) == ["k3", "k4", "k5"]


def test_count_falls_as_the_clock_passes_each_expiry(kv: KeyValueStore, clock: FakeClock) -> None:
    kv.set("a", 1, ttl=10)
    kv.set("b", 1, ttl=20)
    kv.set("c", 1)
    counts = []
    for now in (1005.0, 1015.0, 1025.0):
        clock.now = now
        counts.append(kv.count())
    assert counts == [3, 2, 1]


def test_prune_expired_removes_only_rows_past_their_expiry(
    kv: KeyValueStore, clock: FakeClock
) -> None:
    kv.set("a", 1, ttl=10)
    kv.set("b", 1, ttl=20)
    kv.set("c", 1)
    clock.now = 1015.0
    assert kv.prune_expired() == 1
    assert _stored(kv) == {"b": 1020.0, "c": None}
    assert kv.prune_expired() == 0
    clock.now = 1025.0
    assert kv.prune_expired() == 1
    assert _stored(kv) == {"c": None}
