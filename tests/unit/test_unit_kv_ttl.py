"""ttl() tells how long a key has left."""

import pytest

from edb.core.database import Database


@pytest.fixture
def kv():
    with Database(":memory:") as db:
        yield db.kv


def test_the_seconds_left(kv):
    kv.set("a", 1, ttl=100)
    left = kv.ttl("a")
    assert left is not None and 90 < left <= 100


def test_a_key_that_never_expires(kv):
    kv.set("a", None)
    assert kv.ttl("a") is None


@pytest.mark.parametrize("key", ["missing", "expired"])
def test_no_such_key(kv, key):
    kv.set("expired", 1, ttl=-1)
    with pytest.raises(KeyError, match=key):
        kv.ttl(key)
