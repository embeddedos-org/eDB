"""select() does not read a string as a list of one-letter columns."""

from typing import Any

import pytest

from edb.core.database import Database


def test_a_string_is_refused():
    columns: Any = "id"
    with Database(":memory:") as db:
        db.engine.execute("CREATE TABLE t (i TEXT, d TEXT, id TEXT)")
        db.sql.insert("t", {"i": "1", "d": "2", "id": "3"})
        with pytest.raises(TypeError, match="columns must be a list of column names"):
            db.sql.select("t", columns=columns)
        assert db.sql.select("t", columns=["id"]).rows == [{"id": "3"}]
