"""Key-value queries with a TTL, parsed and run by QueryPlanner.

test_unit_query.py checks that the parser accepts or refuses a ttl; nothing
ran a query with one. These run set, get, exists, list and count against an
in-memory Database with the key-value store's clock replaced by a fixed one,
so expiry is checked without sleeping or reading the wall clock.
"""

import types
from typing import Any

import pytest

from edb.core import keyvalue
from edb.core.database import Database
from edb.query.models import UnifiedQueryResult
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner

START = 1_000_000.0


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fixed = _Clock()
    monkeypatch.setattr(keyvalue, "time", types.SimpleNamespace(time=fixed.time))
    return fixed


@pytest.fixture
def db(clock):
    database = Database(":memory:")
    yield database
    database.close()


def run(db: Database, **body: Any) -> UnifiedQueryResult:
    return QueryPlanner(db).execute(QueryParser().parse({"type": "kv", **body}))


def visible(db: Database, key: str) -> tuple[Any, ...]:
    """What get, exists, list and count each say about *key*."""
    got = run(db, action="get", key=key)
    return (
        (got.data, got.row_count),
        run(db, action="exists", key=key).data["exists"],
        key in run(db, action="list").data,
        run(db, action="count").data["count"],
    )


def test_set_with_a_ttl_reports_when_the_key_expires(db):
    r = run(db, action="set", key="session", value="abc", ttl=30)
    assert r.success, r.error
    assert r.data == {"key": "session", "value": "abc", "expires_at": START + 30}
    plain = run(db, action="set", key="config", value=1)
    assert plain.data["expires_at"] is None


def test_a_key_is_live_before_its_ttl_and_gone_after_it(db, clock):
    run(db, action="set", key="session", value="abc", ttl=30)
    clock.now = START + 29.5
    assert visible(db, "session") == (("abc", 1), True, True, 1)
    clock.now = START + 30.5
    assert visible(db, "session") == ((None, 0), False, False, 0)


def test_every_read_agrees_at_the_exact_moment_of_expiry(db, clock):
    # At expires_at itself the key is still live for get, exists, list and
    # count alike; none of them may disagree with the others.
    run(db, action="set", key="session", value="abc", ttl=30)
    clock.now = START + 30
    assert visible(db, "session") == (("abc", 1), True, True, 1)


def test_an_expired_key_holding_null_is_reported_as_missing(db, clock):
    # get answers None for both a stored null and a missing key; the row count
    # tells them apart, and an expired key is missing.
    run(db, action="set", key="flag", value=None, ttl=5)
    assert run(db, action="get", key="flag").row_count == 1
    clock.now = START + 6
    assert run(db, action="get", key="flag").row_count == 0


def test_a_fractional_ttl_is_honoured(db, clock):
    run(db, action="set", key="blink", value=1, ttl=0.25)
    clock.now = START + 0.2
    assert run(db, action="exists", key="blink").data == {"exists": True}
    clock.now = START + 0.3
    assert run(db, action="exists", key="blink").data == {"exists": False}


def test_setting_a_key_again_without_a_ttl_removes_its_expiry(db, clock):
    run(db, action="set", key="k", value="old", ttl=10)
    r = run(db, action="set", key="k", value="new")
    assert r.data["expires_at"] is None
    clock.now = START + 3600
    assert visible(db, "k") == (("new", 1), True, True, 1)


def test_setting_a_key_again_with_a_ttl_restarts_it(db, clock):
    run(db, action="set", key="k", value="v", ttl=10)
    clock.now = START + 8
    run(db, action="set", key="k", value="v", ttl=10)
    clock.now = START + 15
    assert run(db, action="get", key="k").data == "v"
    clock.now = START + 18.5
    assert run(db, action="get", key="k").row_count == 0


def test_list_pages_skip_expired_keys(db, clock):
    for i in range(5):
        run(db, action="set", key=f"k{i}", value=i, ttl=10 if i % 2 else None)
    clock.now = START + 11
    r = run(db, action="list", limit=2)
    assert r.data == ["k0", "k2"]
    assert r.metadata == {"limit": 2, "offset": 0, "truncated": True}
    rest = run(db, action="list", limit=2, offset=2)
    assert (rest.data, rest.metadata["truncated"]) == (["k4"], False)


def test_delete_of_an_expired_key_still_removes_it(db, clock):
    run(db, action="set", key="k", value=1, ttl=1)
    clock.now = START + 2
    run(db, action="delete", key="k")
    # Setting it again without a TTL must not bring the old expiry back.
    run(db, action="set", key="k", value=2)
    clock.now = START + 100
    assert run(db, action="get", key="k").data == 2
