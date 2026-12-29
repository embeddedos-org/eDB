"""KeyValueStore refuses a ttl that is not a number of seconds."""

import pytest

from edb.core.database import Database


@pytest.fixture
def kv():
    with Database(":memory:") as db:
        yield db.kv


@pytest.mark.parametrize(
    ("ttl", "error"), [(float("nan"), ValueError), (True, TypeError), ("5", TypeError)]
)
def test_a_ttl_that_is_not_a_number_is_refused_and_nothing_is_written(kv, ttl, error):
    with pytest.raises(error, match="ttl must"):
        kv.set("k", "v", ttl=ttl)
    with pytest.raises(error, match="ttl must"):
        kv.set_many({"k": "v"}, ttl=ttl)
    assert not kv.exists("k")


def test_zero_and_negative_still_expire_at_once_and_numbers_still_work(kv):
    kv.set("zero", 1, ttl=-1)
    assert kv.get("zero") is None
    kv.set("int", 1, ttl=60)
    kv.set("float", 1, ttl=0.5e3)
    assert kv.get("int") == kv.get("float") == 1
