"""create_index() refuses a field list it cannot make a usable index from."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize(
    ("fields", "error", "message"),
    [
        ([], ValueError, "must not be empty"),
        ("title", TypeError, "must be a list"),
        (None, TypeError, "must be a list"),
        (["a", "A"], ValueError, "given twice"),
        (["doc_id"], ValueError, "reserved"),
        (["Rank"], ValueError, "reserved"),
        (["title", "rowid"], ValueError, "reserved"),
    ],
)
def test_refused_and_nothing_created(fields, error, message):
    with Database(":memory:") as db:
        with pytest.raises(error, match=message):
            db.fts.create_index("i", fields)
        assert db.fts.list_indexes() == []


def test_an_ordinary_list_still_works():
    with Database(":memory:") as db:
        db.fts.create_index("i", ["title", "rank_no"])
        db.fts.index_document("i", "1", {"title": "hello", "rank_no": "x"})
        assert [r.doc_id for r in db.fts.search("i", "hello")] == ["1"]
