"""{} is a document for the query layer, as for the store and the API."""

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def run():
    with Database(":memory:") as db:
        def execute(action, **fields):
            query = {"type": "document", "action": action, "collection": "c", **fields}
            return QueryPlanner(db).execute(QueryParser().parse(query))

        yield execute


def test_insert(run):
    assert run("insert", data={}, doc_id="d").success
    assert run("find_by_id", doc_id="d").data["data"] == {}


def test_update_can_clear_a_document(run):
    run("insert", data={"a": 1}, doc_id="d")
    assert run("update", doc_id="d", data={}).data["data"] == {"a": 1}
    assert run("update", doc_id="d", data={}, merge=False).data["data"] == {}


def test_missing_data_is_still_an_error(run):
    assert run("insert").error == "Insert requires 'data'"
    assert run("update", doc_id="d").error == "Update requires 'doc_id' and 'data'"
