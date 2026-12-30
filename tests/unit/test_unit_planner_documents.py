"""Document queries parsed and run by QueryPlanner against an in-memory Database.

test_unit_query.py runs each document action once with its defaults. These
check the options the query passes through to the store -- merge, doc_id,
filter, limit and offset -- and that a document query stays inside the
collection it names.
"""

from typing import Any

import pytest

from edb.core.database import Database
from edb.query.models import UnifiedQueryResult
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    database = Database(":memory:")
    yield database
    database.close()


def run(db: Database, **body: Any) -> UnifiedQueryResult:
    return QueryPlanner(db).execute(QueryParser().parse({"type": "document", **body}))


def test_update_with_merge_false_replaces_the_whole_document(db):
    db.docs.insert("users", {"name": "Ada", "role": "admin"}, doc_id="u1")
    r = run(db, action="update", collection="users", doc_id="u1", data={"name": "Bob"}, merge=False)
    assert r.success, r.error
    assert r.data["data"] == {"name": "Bob"}
    assert db.docs.find_by_id("users", "u1").data == {"name": "Bob"}


def test_a_merge_replaces_a_nested_object_rather_than_merging_into_it(db):
    db.docs.insert("cfg", {"db": {"host": "a", "port": 1}, "debug": True}, doc_id="c1")
    r = run(db, action="update", collection="cfg", doc_id="c1", data={"db": {"host": "b"}})
    assert r.success, r.error
    assert r.data["data"] == {"db": {"host": "b"}, "debug": True}


def test_an_update_keeps_the_documents_id_and_created_at(db):
    inserted = run(db, action="insert", collection="notes", doc_id="n1", data={"t": "a"})
    updated = run(db, action="update", collection="notes", doc_id="n1", data={"t": "b"})
    assert updated.data["id"] == "n1"
    assert updated.data["collection"] == "notes"
    assert updated.data["created_at"] == inserted.data["created_at"]


def test_an_insert_without_doc_id_gets_an_id_that_finds_it(db):
    r = run(db, action="insert", collection="notes", data={"t": "hello"})
    assert r.success, r.error
    new_id = r.data["id"]
    assert isinstance(new_id, str) and new_id
    found = run(db, action="find_by_id", collection="notes", doc_id=new_id)
    assert (found.row_count, found.data["data"]) == (1, {"t": "hello"})


def test_two_inserts_without_doc_id_get_different_ids(db):
    a = run(db, action="insert", collection="notes", data={"t": 1})
    b = run(db, action="insert", collection="notes", data={"t": 1})
    assert a.data["id"] != b.data["id"]
    assert run(db, action="count", collection="notes").data == {"count": 2}


def test_an_insert_with_an_existing_doc_id_replaces_that_document(db):
    run(db, action="insert", collection="notes", doc_id="n1", data={"a": 1, "b": 2})
    r = run(db, action="insert", collection="notes", doc_id="n1", data={"c": 3})
    assert r.success, r.error
    assert db.docs.find_by_id("notes", "n1").data == {"c": 3}
    assert run(db, action="count", collection="notes").data == {"count": 1}


def test_count_with_a_filter_counts_only_the_matching_documents(db):
    for i, kind in enumerate(["a", "b", "a", "a"]):
        db.docs.insert("items", {"kind": kind}, doc_id=f"i{i}")
    r = run(db, action="count", collection="items", filter={"kind": "a"})
    assert (r.data, r.row_count) == ({"count": 3}, 3)


def test_find_pages_over_the_matching_documents_only(db):
    for i in range(10):
        db.docs.insert("items", {"i": i, "even": i % 2 == 0}, doc_id=f"d{i}")
    r = run(db, action="find", collection="items", filter={"even": True}, limit=2, offset=1)
    assert r.success, r.error
    assert [d["data"]["i"] for d in r.data] == [2, 4]
    assert r.metadata == {"limit": 2, "offset": 1, "truncated": True}
    last = run(db, action="find", collection="items", filter={"even": True}, limit=2, offset=3)
    assert [d["data"]["i"] for d in last.data] == [6, 8]
    assert last.metadata["truncated"] is False


def test_find_in_a_collection_that_does_not_exist_is_an_empty_page(db):
    r = run(db, action="find", collection="nothing_here")
    assert r.success, r.error
    assert (r.data, r.row_count) == ([], 0)
    assert r.metadata["truncated"] is False


def test_list_collections_of_an_empty_database_is_empty(db):
    r = run(db, action="list_collections")
    assert r.success, r.error
    assert (r.data, r.row_count) == ([], 0)


def test_a_doc_id_is_scoped_to_its_collection(db):
    db.docs.insert("a", {"v": "in a"}, doc_id="same")
    db.docs.insert("b", {"v": "in b"}, doc_id="same")
    r = run(db, action="delete", collection="a", doc_id="same")
    assert r.data == {"deleted": True}
    assert run(db, action="find_by_id", collection="a", doc_id="same").data is None
    kept = run(db, action="find_by_id", collection="b", doc_id="same")
    assert kept.data["data"] == {"v": "in b"}


def test_collection_names_are_case_sensitive(db):
    db.docs.insert("Notes", {"v": 1})
    assert run(db, action="count", collection="notes").data == {"count": 0}
    assert run(db, action="count", collection="Notes").data == {"count": 1}


def test_non_ascii_collection_ids_and_data_round_trip(db):
    data = {"título": "Café ☕", "tags": ["日本", "Ελλάδα"]}
    run(db, action="insert", collection="notizen", doc_id="ключ-1", data=data)
    r = run(db, action="find", collection="notizen", filter={"título": "Café ☕"})
    assert [(d["id"], d["data"]) for d in r.data] == [("ключ-1", data)]
