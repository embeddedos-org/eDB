"""insert() refuses an id or a collection SQLite would convert to text."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize("doc_id", [7, 1.5, b"x"])
def test_doc_id_must_be_a_string(doc_id):
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match="doc_id must be a str or None"):
            db.docs.insert("c", {}, doc_id=doc_id)
        assert db.docs.list_collections() == []


@pytest.mark.parametrize("collection", [None, 3])
def test_collection_must_be_a_string(collection):
    with Database(":memory:") as db, pytest.raises(TypeError, match="collection must be a str"):
        db.docs.insert(collection, {})


def test_the_returned_id_is_the_stored_one():
    with Database(":memory:") as db:
        assert db.docs.insert("c", {}, doc_id="7").id == db.docs.find("c")[0].id == "7"
