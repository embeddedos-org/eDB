# SPDX-License-Identifier: MIT
"""DocumentStore writes inside Database.transaction(), and across reopening.

insert(), delete(), create_collection() and drop_collection() each call
StorageEngine.commit(), which does nothing while the connection is inside a
transaction. So inside Database.transaction() they join the caller's
transaction: undone if the block raises, and not visible to another connection
until the outermost transaction commits. test_unit_document.py and
test_unit_database.py pin that only for update() and insert_many(); these tests
pin it for the single-document writes, and pin that what was committed comes
back from a file database after it is closed and reopened, values, order and
created_at included.
"""

import pytest

from edb.core.database import Database


class _BoomError(Exception):
    pass


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "docs.db")


@pytest.fixture
def db(path):
    database = Database(path)
    yield database
    database.close()


def _ids(db, collection):
    return [d.id for d in db.docs.find(collection)]


def test_insert_in_a_block_that_raises_is_undone(db):
    db.docs.insert("c", {"keep": True}, doc_id="before")
    with pytest.raises(_BoomError), db.transaction():
        db.docs.insert("c", {"keep": False}, doc_id="inside")
        assert _ids(db, "c") == ["before", "inside"]
        raise _BoomError
    assert _ids(db, "c") == ["before"]
    assert db.docs.find_by_id("c", "inside") is None


def test_reinsert_in_a_block_that_raises_restores_the_old_document(db):
    original = db.docs.insert("c", {"v": 1}, doc_id="d1")
    with pytest.raises(_BoomError), db.transaction():
        db.docs.insert("c", {"v": 2}, doc_id="d1")
        raise _BoomError
    doc = db.docs.find_by_id("c", "d1")
    assert doc.data == {"v": 1}
    assert doc.created_at == original.created_at


def test_delete_in_a_block_that_raises_is_undone(db):
    db.docs.insert("c", {"v": 1}, doc_id="d1")
    with pytest.raises(_BoomError), db.transaction():
        assert db.docs.delete("c", "d1") is True
        assert db.docs.find_by_id("c", "d1") is None
        raise _BoomError
    assert db.docs.find_by_id("c", "d1").data == {"v": 1}


def test_drop_collection_in_a_block_that_raises_is_undone(db):
    db.docs.insert("c", {"v": 1}, doc_id="d1")
    db.docs.insert("c", {"v": 2}, doc_id="d2")
    with pytest.raises(_BoomError), db.transaction():
        db.docs.drop_collection("c")
        assert db.docs.list_collections() == []
        raise _BoomError
    assert db.docs.list_collections() == ["c"]
    assert _ids(db, "c") == ["d1", "d2"]


def test_create_collection_in_a_block_that_raises_is_undone(db):
    with pytest.raises(_BoomError), db.transaction():
        db.docs.create_collection("new")
        raise _BoomError
    assert db.docs.list_collections() == []


def test_writes_in_a_block_are_unseen_by_another_connection_until_it_ends(db, path):
    db.docs.insert("c", {"v": 0}, doc_id="d0")
    other = Database(path)
    try:
        with db.transaction():
            db.docs.insert("c", {"v": 1}, doc_id="d1")
            db.docs.delete("c", "d0")
            # The other connection still sees the last committed state.
            assert _ids(other, "c") == ["d0"]
        assert _ids(other, "c") == ["d1"]
    finally:
        other.close()


def test_documents_survive_closing_and_reopening(path):
    data = {
        "text": "café 日本 \U0001f600",
        "big": 2**80,
        "neg": -(2**63) - 1,
        "float": 0.1 + 0.2,
        "tiny": 5e-324,
        "flags": [True, False, None],
        "nested": {"a": [{"b": []}, {}]},
        "": "empty key",
    }
    with Database(path) as first:
        first.docs.insert("c", {"n": 1}, doc_id="z")
        written = first.docs.insert("c", data, doc_id="a")
        first.docs.insert("c", {"n": 3}, doc_id="m")
    with Database(path) as second:
        doc = second.docs.find_by_id("c", "a")
        assert doc.data == data
        assert doc.data["float"] == 0.1 + 0.2
        assert doc.created_at == written.created_at
        # Insertion order, not id order, is what find() returns after a reopen.
        assert _ids(second, "c") == ["z", "a", "m"]
        assert second.docs.list_collections() == ["c"]


def test_an_update_after_reopening_keeps_the_original_created_at(path):
    with Database(path) as first:
        written = first.docs.insert("c", {"a": 1}, doc_id="d1")
    with Database(path) as second:
        updated = second.docs.update("c", "d1", {"b": 2})
        assert updated.created_at == written.created_at
    with Database(path) as third:
        doc = third.docs.find_by_id("c", "d1")
        assert doc.data == {"a": 1, "b": 2}
        assert doc.created_at == written.created_at


def test_a_rolled_back_insert_is_not_there_after_reopening(path):
    with Database(path) as first:
        first.docs.insert("c", {"v": 1}, doc_id="kept")
        with pytest.raises(_BoomError), first.transaction():
            first.docs.insert("c", {"v": 2}, doc_id="lost")
            raise _BoomError
    with Database(path) as second:
        assert _ids(second, "c") == ["kept"]
