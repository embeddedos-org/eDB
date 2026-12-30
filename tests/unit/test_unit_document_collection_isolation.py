# SPDX-License-Identifier: MIT
"""DocumentStore keeps collections apart (edb.core.document).

Every row of _documents carries its collection, and the primary key is
(doc_id, collection), so the same doc_id may live in two collections as two
documents. test_unit_document.py uses distinct ids per collection throughout,
so nothing pins that an operation on one collection leaves a same-id document
in another untouched. These tests do, for every method that takes a
collection, and also pin that collection names are matched exactly (no LIKE
wildcards, no case folding, no trimming) and that an empty or never-created
collection behaves as empty rather than as an error.
"""

import pytest

from edb.core.document import DocumentStore
from edb.core.engine import StorageEngine


@pytest.fixture
def store():
    return DocumentStore(StorageEngine(":memory:"))


@pytest.fixture
def twins(store):
    """Document "d1" in two collections, with different data."""
    store.insert("alpha", {"v": "a", "n": 1}, doc_id="d1")
    store.insert("beta", {"v": "b", "n": 2}, doc_id="d1")
    return store


def test_the_same_id_in_two_collections_is_two_documents(twins):
    a = twins.find_by_id("alpha", "d1")
    b = twins.find_by_id("beta", "d1")
    assert a is not None and b is not None
    assert (a.collection, a.data) == ("alpha", {"v": "a", "n": 1})
    assert (b.collection, b.data) == ("beta", {"v": "b", "n": 2})


def test_reinserting_an_id_replaces_only_its_own_collection(twins):
    twins.insert("alpha", {"v": "a2"}, doc_id="d1")
    assert twins.find_by_id("alpha", "d1").data == {"v": "a2"}
    assert twins.find_by_id("beta", "d1").data == {"v": "b", "n": 2}


def test_update_changes_only_its_own_collection(twins):
    updated = twins.update("alpha", "d1", {"n": 10})
    assert updated is not None and updated.collection == "alpha"
    assert twins.find_by_id("alpha", "d1").data == {"v": "a", "n": 10}
    assert twins.find_by_id("beta", "d1").data == {"v": "b", "n": 2}


def test_update_of_an_id_that_exists_only_elsewhere_returns_none(twins):
    twins.insert("gamma", {"only": True}, doc_id="g1")
    assert twins.update("alpha", "g1", {"x": 1}) is None
    assert twins.find_by_id("alpha", "g1") is None
    assert twins.find_by_id("gamma", "g1").data == {"only": True}


def test_delete_removes_only_its_own_collection(twins):
    assert twins.delete("alpha", "d1") is True
    assert twins.find_by_id("alpha", "d1") is None
    assert twins.find_by_id("beta", "d1").data == {"v": "b", "n": 2}
    # Deleting it again from alpha finds nothing, though beta still has d1.
    assert twins.delete("alpha", "d1") is False


def test_find_and_count_see_only_their_own_collection(twins):
    twins.insert("alpha", {"v": "b", "n": 3}, doc_id="d2")
    assert [d.id for d in twins.find("alpha")] == ["d1", "d2"]
    assert [d.id for d in twins.find("beta")] == ["d1"]
    # The filter value "b" is in both collections; only alpha's match counts.
    assert [d.id for d in twins.find("alpha", filter_dict={"v": "b"})] == ["d2"]
    assert twins.count("alpha") == 2
    assert twins.count("beta") == 1
    assert twins.count("alpha", filter_dict={"v": "b"}) == 1


def test_drop_collection_leaves_other_collections_alone(twins):
    twins.drop_collection("alpha")
    assert twins.find("alpha") == []
    assert twins.count("alpha") == 0
    assert twins.find_by_id("beta", "d1").data == {"v": "b", "n": 2}
    assert twins.list_collections() == ["beta"]


@pytest.mark.parametrize("pattern", ["%", "_eta", "b%", "BETA", "beta ", " beta"])
def test_collection_names_match_exactly(twins, pattern):
    # Names are bound as parameters and compared with =, so LIKE wildcards,
    # another case, or surrounding spaces name a different, empty collection.
    assert twins.find(pattern) == []
    assert twins.count(pattern) == 0
    assert twins.find_by_id(pattern, "d1") is None
    assert twins.delete(pattern, "d1") is False
    twins.drop_collection(pattern)
    assert twins.find_by_id("beta", "d1") is not None
    assert sorted(twins.list_collections()) == ["alpha", "beta"]


def test_unicode_and_quote_bearing_collection_names_are_distinct(store):
    names = ["café", "café", "日本", "it's", 'say "hi"', "a;b"]
    for i, name in enumerate(names):
        store.insert(name, {"i": i}, doc_id="x")
    assert sorted(store.list_collections()) == sorted(names)
    for i, name in enumerate(names):
        assert store.find_by_id(name, "x").data == {"i": i}
        assert store.count(name) == 1


def test_a_created_but_empty_collection_is_listed_and_empty(store):
    store.create_collection("empty")
    assert store.list_collections() == ["empty"]
    assert store.find("empty") == []
    assert store.count("empty") == 0
    assert store.count("empty", filter_dict={"a": 1}) == 0


def test_a_collection_that_was_never_created_reads_as_empty(store):
    assert store.find("ghost") == []
    assert store.find("ghost", limit=5, offset=3) == []
    assert store.count("ghost") == 0
    assert store.find_by_id("ghost", "d1") is None
    assert store.update("ghost", "d1", {"a": 1}) is None
    assert store.delete("ghost", "d1") is False
    # None of those reads or failed writes created it.
    assert store.list_collections() == []


def test_deleting_the_last_document_keeps_the_collection(store):
    store.insert("c", {"a": 1}, doc_id="d1")
    assert store.delete("c", "d1") is True
    assert store.list_collections() == ["c"]
    assert store.count("c") == 0


def test_inserting_into_a_dropped_collection_recreates_it_empty(twins):
    twins.drop_collection("alpha")
    twins.insert("alpha", {"fresh": True}, doc_id="d9")
    assert sorted(twins.list_collections()) == ["alpha", "beta"]
    assert [d.id for d in twins.find("alpha")] == ["d9"]
