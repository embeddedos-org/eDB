"""create_index() compares the fields, not the type of the sequence holding them."""

from typing import Any

import pytest

from edb.core.database import Database


def test_a_repeated_call_with_a_tuple_does_nothing():
    fields: Any = ("title", "body")
    with Database(":memory:") as db:
        db.fts.create_index("i", fields)
        db.fts.index_document("i", "1", {"title": "hello"})
        db.fts.create_index("i", fields)
        db.fts.create_index("i", ["title", "body"])
        assert [r.doc_id for r in db.fts.search("i", "hello")] == ["1"]


def test_other_fields_are_still_refused():
    other: Any = ("body",)
    with Database(":memory:") as db:
        db.fts.create_index("i", ["title"])
        with pytest.raises(ValueError, match="already exists with fields"):
            db.fts.create_index("i", other)
