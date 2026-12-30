"""KeyValueStore values and keys: what goes in is what comes out.

Values are stored as JSON, so every JSON type must come back as the same type
through get() and get_many() -- a falsy value must not read as a missing key,
1.0 must not come back as 1, True must not come back as 1. A value JSON cannot
encode must be refused before anything is written, by set() and by
set_many(). Keys are compared exactly: case, whitespace, unicode and the empty
string are all distinct keys.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from edb.core.engine import StorageEngine
from edb.core.keyvalue import KeyValueStore


@pytest.fixture
def kv() -> KeyValueStore:
    return KeyValueStore(StorageEngine(":memory:"))


ROUND_TRIP_VALUES: list[Any] = [
    0,
    -7,
    2**62,
    1.0,
    -0.5,
    True,
    False,
    "",
    "plain",
    "naïve café ☕ \U0001f600 中文",
    'line1\nline2\ttab "quoted" \\ back',
    [],
    {},
    [1, "two", 3.0, None, True],
    {"nested": {"deep": [{"x": 1}, {"y": [2, 3]}]}, "empty": {}},
]


@pytest.mark.parametrize("value", ROUND_TRIP_VALUES, ids=repr)
def test_get_returns_the_same_value_and_type(kv: KeyValueStore, value: Any) -> None:
    kv.set("k", value)
    got = kv.get("k")
    assert got == value
    assert type(got) is type(value)


def test_get_many_returns_the_same_values_and_types(kv: KeyValueStore) -> None:
    mapping = {f"k{i}": v for i, v in enumerate(ROUND_TRIP_VALUES)}
    kv.set_many(mapping)
    got = kv.get_many(list(mapping))
    assert got == mapping
    assert {k: type(v) for k, v in got.items()} == {k: type(v) for k, v in mapping.items()}


def test_get_many_includes_a_key_that_holds_none(kv: KeyValueStore) -> None:
    # A key holding JSON null exists, so get_many() reports it, unlike a
    # missing key.
    kv.set("null", None)
    assert kv.get_many(["null", "missing"]) == {"null": None}


@pytest.mark.parametrize("value", [0, False, "", [], {}], ids=repr)
def test_a_falsy_value_is_a_live_key(kv: KeyValueStore, value: Any) -> None:
    kv.set("k", value)
    assert kv.exists("k") is True
    assert kv.list_keys() == ["k"]
    assert kv.count() == 1


def test_a_tuple_comes_back_as_a_list(kv: KeyValueStore) -> None:
    kv.set("k", (1, 2, (3, 4)))
    assert kv.get("k") == [1, 2, [3, 4]]


def test_a_large_value_round_trips(kv: KeyValueStore) -> None:
    big = "x" * 1_000_000 + "\U0001f600"
    kv.set("big", big)
    assert kv.get("big") == big


@pytest.mark.parametrize("value", [object(), {1, 2}, b"bytes"], ids=["object", "set", "bytes"])
def test_set_refuses_a_value_json_cannot_encode_and_keeps_the_old_one(
    kv: KeyValueStore, value: Any
) -> None:
    kv.set("k", "old")
    with pytest.raises(TypeError):
        kv.set("k", value)
    assert kv.get("k") == "old"
    assert kv.count() == 1


def test_set_many_with_one_unencodable_value_writes_nothing(kv: KeyValueStore) -> None:
    kv.set("a", "old")
    with pytest.raises(TypeError):
        kv.set_many({"a": "new", "b": 2, "c": object()})
    assert kv.get_many(["a", "b", "c"]) == {"a": "old"}
    assert kv._e.conn.in_transaction is False


def test_set_many_unencodable_value_inside_a_transaction_keeps_it_open(
    kv: KeyValueStore,
) -> None:
    kv._e.execute("BEGIN")
    kv.set("earlier", 1)
    with pytest.raises(TypeError):
        kv.set_many({"b": object()})
    # The refusal happens before any SQL, so the caller's transaction and its
    # earlier write are untouched.
    assert kv._e.conn.in_transaction is True
    kv._e.execute("COMMIT")
    assert kv.get("earlier") == 1
    assert kv.get("b") is None


def test_keys_are_compared_exactly(kv: KeyValueStore) -> None:
    keys = ["k", "K", " k", "k ", "", "\uff4b", "k\x00", "é", "e\u0301"]
    for i, key in enumerate(keys):
        kv.set(key, i)
    assert kv.count() == len(keys)
    assert [kv.get(key) for key in keys] == list(range(len(keys)))
    assert kv.get_many(keys) == {key: i for i, key in enumerate(keys)}


def test_the_empty_string_is_a_key_like_any_other(kv: KeyValueStore) -> None:
    kv.set("", "empty")
    assert kv.exists("") is True
    assert kv.get("") == "empty"
    assert kv.delete("") is True
    assert kv.exists("") is False


def test_values_are_stored_as_json_text(kv: KeyValueStore) -> None:
    # Other readers of the database file (the SQL route, a backup) see the
    # JSON encoding, not a Python repr.
    kv.set("k", {"a": [1, True, None]})
    row = kv._e.fetchone("SELECT value FROM _kv WHERE key = 'k'")
    assert isinstance(row, sqlite3.Row)
    assert row["value"] == '{"a": [1, true, null]}'


def test_kv_entry_model_dump(kv: KeyValueStore) -> None:
    entry = kv.set("k", {"v": 1})
    assert entry.model_dump() == {"key": "k", "value": {"v": 1}, "expires_at": None}
    assert entry.model_dump(mode="json") == entry.model_dump()
