"""index_document() refuses an id that a later replace or delete could not match."""

import pytest

from edb.core.database import Database


@pytest.mark.parametrize("doc_id", [None, 1, b"1"])
def test_doc_id_must_be_a_string(doc_id):
    with Database(":memory:") as db:
        db.fts.create_index("i", ["t"])
        with pytest.raises(TypeError, match="doc_id must be a str"):
            db.fts.index_document("i", doc_id, {"t": "x"})
        assert db.fts.search("i", "x") == []


def test_a_string_id_is_replaced_and_deleted():
    with Database(":memory:") as db:
        db.fts.create_index("i", ["t"])
        db.fts.index_document("i", "1", {"t": "x"})
        db.fts.index_document("i", "1", {"t": "x"})
        assert [r.doc_id for r in db.fts.search("i", "x")] == ["1"]
        assert db.fts.delete_document("i", "1") is True
