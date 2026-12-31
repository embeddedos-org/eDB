"""A key that is not a string is refused before anything is written."""

from typing import Any

import pytest

from edb.core.database import Database


@pytest.mark.parametrize("key", [None, 5, b"k", ("a",)])
def test_set_refuses_a_key_that_is_not_a_string(key):
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match="key must be a str"):
            db.kv.set(key, 1)
        assert db.kv.count() == 0


def test_set_many_writes_nothing_if_one_key_is_not_a_string():
    mapping: dict[Any, int] = {"a": 1, None: 2}
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match="key must be a str, not NoneType"):
            db.kv.set_many(mapping)
        assert db.kv.count() == 0


def test_string_keys_still_work():
    with Database(":memory:") as db:
        db.kv.set("", 1)
        db.kv.set_many({"a": 2})
        assert db.kv.list_keys() == ["", "a"]
