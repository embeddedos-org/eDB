"""get_many() does not look up a string letter by letter."""

from typing import Any

import pytest

from edb.core.database import Database


@pytest.mark.parametrize("keys", ["user:1", ""])
def test_a_string_is_refused(keys):
    given: Any = keys
    with Database(":memory:") as db:
        db.kv.set("user:1", "Ada")
        with pytest.raises(TypeError, match="keys must be a list of keys, not a str"):
            db.kv.get_many(given)
        assert db.kv.get_many(["user:1"]) == {"user:1": "Ada"}
        assert db.kv.get_many([]) == {}
