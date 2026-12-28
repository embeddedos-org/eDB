"""Only a dict is stored as a document, so a filter can read every document."""

from typing import Any

import pytest

from edb.core.database import Database


@pytest.mark.parametrize("data", [[1, 2], "text", 5, None])
def test_insert_refuses_data_that_is_not_a_dict(data):
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match="a document must be a dict"):
            db.docs.insert("c", data)
        assert db.docs.list_collections() == []


def test_insert_many_writes_nothing_if_one_document_is_not_a_dict():
    docs: list[Any] = [{"a": 1}, [2]]
    with Database(":memory:") as db:
        with pytest.raises(TypeError, match="a document must be a dict, not list"):
            db.docs.insert_many("c", docs)
        assert db.docs.count("c") == 0


@pytest.mark.parametrize("merge", [True, False])
def test_update_refuses_data_that_is_not_a_dict(merge):
    data: Any = [1]
    with Database(":memory:") as db:
        doc = db.docs.insert("c", {"a": 1})
        with pytest.raises(TypeError, match="a document must be a dict"):
            db.docs.update("c", doc.id, data, merge=merge)
        assert [d.data for d in db.docs.find("c", {"a": 1})] == [{"a": 1}]
