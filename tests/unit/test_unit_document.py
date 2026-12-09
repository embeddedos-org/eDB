"""Unit tests for edb.core.document — DocumentStore (#88 coverage drive).

Whole-module slice: document.py measured 8 missed statements /
86.32% at a8adc644 (unit scope) — insert_many, the find()
filter_fn / offset / limit lines, count() with a filter, and
drop_collection() had no unit coverage at all. These tests use
the real StorageEngine on an in-memory database, mirroring
test_unit_kv.py's approach.

Behaviour pinned as the code implements it:

- insert() auto-creates its collection and returns a Document
  with the caller's explicit doc_id, or a generated UUID when
  none is given; inserting the same id again replaces the data.
- find() applies filter_dict (equality on every key), then
  filter_fn, then offset, then limit — in that order.
- update() merges by default, replaces with merge=False, and
  returns None for a missing document.
- delete() reports the DELETE rowcount: True exactly when a
  row existed.
- count(filter_dict=...) is defined as len(find(...)).
- drop_collection() removes the documents and the collection
  row; dropping a collection that does not exist is silent.
- created_at is stored with the document: every read returns the
  time of the insert, and update() keeps it. Rows written before
  the column existed read back with created_at None.
"""

import itertools
import sqlite3
import threading
from contextlib import suppress

import pytest

from edb.core.database import Database
from edb.core.document import Document, DocumentStore
from edb.core.engine import StorageEngine


@pytest.fixture
def store():
    engine = StorageEngine(":memory:")
    return DocumentStore(engine)


@pytest.fixture
def populated(store):
    store.insert("users", {"name": "ada", "role": "admin", "age": 36}, doc_id="u1")
    store.insert("users", {"name": "grace", "role": "user", "age": 40}, doc_id="u2")
    store.insert("users", {"name": "alan", "role": "user", "age": 41}, doc_id="u3")
    store.insert("logs", {"msg": "boot"}, doc_id="l1")
    return store


# --- collections & insert ---------------------------------------------------


def test_create_collection_is_idempotent_and_listed(store):
    store.create_collection("a")
    store.create_collection("a")
    store.create_collection("b")

    assert store.list_collections() == ["a", "b"]


def test_insert_with_explicit_id_returns_document(store):
    doc = store.insert("c", {"x": 1}, doc_id="d1")

    assert doc.id == "d1"
    assert doc.collection == "c"
    assert doc.data == {"x": 1}
    assert store.list_collections() == ["c"]  # auto-created


def test_insert_without_id_generates_one(store):
    doc = store.insert("c", {"x": 2})

    assert doc.id
    assert store.find_by_id("c", doc.id).data == {"x": 2}


def test_insert_same_id_replaces_data(store):
    store.insert("c", {"v": 1}, doc_id="d1")
    store.insert("c", {"v": 2}, doc_id="d1")

    assert store.count("c") == 1
    assert store.find_by_id("c", "d1").data == {"v": 2}


def test_insert_many_returns_documents_in_order(store):
    docs = store.insert_many("c", [{"n": 1}, {"n": 2}, {"n": 3}])

    assert [d.data["n"] for d in docs] == [1, 2, 3]
    assert all(d.collection == "c" for d in docs)
    assert store.count("c") == 3


def test_insert_many_empty_list(store):
    assert store.insert_many("c", []) == []
    assert store.count("c") == 0


# insert_many() writes every document or none (eDB#360).


def test_insert_many_with_an_unstorable_document_writes_nothing(store):
    with pytest.raises(TypeError):
        store.insert_many("c", [{"a": 1}, {"b": 2}, {"bad": {1, 2}}])
    assert store.find("c") == []


def test_an_interrupted_insert_many_writes_nothing_and_leaves_no_transaction(store, monkeypatch):
    real_execute = StorageEngine.execute
    seen = {"inserts": 0}

    def execute(engine, sql, params=()):
        if sql.startswith("INSERT INTO _documents"):
            seen["inserts"] += 1
            if seen["inserts"] == 2:
                raise KeyboardInterrupt
        return real_execute(engine, sql, params)

    monkeypatch.setattr(StorageEngine, "execute", execute)
    with pytest.raises(KeyboardInterrupt):
        store.insert_many("c", [{"a": 1}, {"b": 2}, {"c": 3}])
    monkeypatch.undo()
    assert store.find("c") == []
    assert not store._e.conn.in_transaction


def test_a_failed_insert_many_is_undone_inside_the_callers_transaction(tmp_path):
    # The caller catches the error and commits: none of the batch may be kept.
    db = Database(str(tmp_path / "d.db"))
    with db.transaction():
        db.docs.insert("c", {"keep": 1})
        with pytest.raises(TypeError):
            db.docs.insert_many("c", [{"a": 1}, {"bad": {1}}])
        db.docs.insert("c", {"keep": 2})
    assert [d.data for d in db.docs.find("c")] == [{"keep": 1}, {"keep": 2}]
    db.close()


def test_a_write_that_fails_mid_batch_is_undone_inside_the_callers_transaction(
    tmp_path, monkeypatch
):
    # The second document's INSERT fails after the first is written, so the
    # savepoint has a row to undo; the caller catches the error and commits.
    db = Database(str(tmp_path / "d.db"))
    real_execute = StorageEngine.execute
    seen = {"n": 0}

    def execute(engine, sql, params=()):
        if sql.startswith("INSERT INTO _documents"):
            seen["n"] += 1
            if seen["n"] == 2:
                raise sqlite3.OperationalError("disk I/O error")
        return real_execute(engine, sql, params)

    with db.transaction():
        db.docs.insert("c", {"keep": 1})
        monkeypatch.setattr(StorageEngine, "execute", execute)
        with pytest.raises(sqlite3.OperationalError):
            db.docs.insert_many("c", [{"a": 1}, {"b": 2}, {"c": 3}])
        monkeypatch.undo()
        db.docs.insert("c", {"keep": 2})
    assert seen["n"] == 2
    assert [d.data for d in db.docs.find("c")] == [{"keep": 1}, {"keep": 2}]
    db.close()


def test_a_batch_whose_own_undo_fails_is_still_not_committable(tmp_path, monkeypatch):
    # The batch's INSERT fails, and so does the ROLLBACK TO SAVEPOINT that would
    # undo it, so the batch's rows are still pending in the caller's
    # transaction. Releasing the savepoint there would keep them, and the caller
    # catches the error and commits: the batch must still not be stored.
    db = Database(str(tmp_path / "d.db"))
    real_execute = StorageEngine.execute
    seen = {"insert": 0, "rollback_to": 0}

    def execute(engine, sql, params=()):
        if sql.startswith("INSERT INTO _documents"):
            seen["insert"] += 1
            if seen["insert"] == 2:
                raise sqlite3.OperationalError("disk I/O error")
        if sql.startswith("ROLLBACK TO SAVEPOINT"):
            seen["rollback_to"] += 1
            raise sqlite3.OperationalError("disk I/O error")
        return real_execute(engine, sql, params)

    with suppress(sqlite3.OperationalError), db.transaction():
        db.docs.insert("c", {"keep": 1})
        monkeypatch.setattr(StorageEngine, "execute", execute)
        # The caller gets the error that failed the batch, not the cleanup's.
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            db.docs.insert_many("c", [{"a": 1}, {"b": 2}, {"c": 3}])
        monkeypatch.undo()

    assert seen["insert"] == 2, "the failing INSERT was never reached"
    assert seen["rollback_to"] == 1, "the savepoint undo was never attempted"
    # Not one document of the batch survived the caller's commit.
    assert [d.data for d in db.docs.find("c")] == []
    assert not db.docs._e.conn.in_transaction
    db.close()


def test_insert_many_inside_a_transaction_joins_it(tmp_path):
    db = Database(str(tmp_path / "d.db"))
    with pytest.raises(RuntimeError), db.transaction():
        db.docs.insert_many("c", [{"a": 1}, {"b": 2}])
        raise RuntimeError("abort")
    assert db.docs.find("c") == []
    with db.transaction():
        db.docs.insert_many("c", [{"a": 1}, {"b": 2}])
    assert [d.data for d in db.docs.find("c")] == [{"a": 1}, {"b": 2}]
    db.close()


def test_insert_many_creates_the_collection(store):
    store.insert_many("fresh", [{"a": 1}])
    assert "fresh" in store.list_collections()


# --- find_by_id / find -------------------------------------------------------


def test_find_by_id_hit_and_miss(populated):
    assert populated.find_by_id("users", "u2").data["name"] == "grace"
    assert populated.find_by_id("users", "nope") is None
    assert populated.find_by_id("nope", "u1") is None


def test_find_all_in_collection(populated):
    docs = populated.find("users")

    assert {d.id for d in docs} == {"u1", "u2", "u3"}
    assert populated.find("empty") == []


def test_find_filter_dict_requires_every_key(populated):
    assert [d.id for d in populated.find("users", filter_dict={"role": "user"})] == [
        "u2",
        "u3",
    ]
    assert populated.find(
        "users", filter_dict={"role": "user", "name": "ada"}
    ) == []


def test_find_filter_fn(populated):
    docs = populated.find("users", filter_fn=lambda d: d["age"] >= 40)

    assert {d.id for d in docs} == {"u2", "u3"}


def test_find_offset_and_limit(populated):
    def ids(docs):
        return [d.id for d in docs]

    assert ids(populated.find("users", offset=1)) == ["u2", "u3"]
    assert ids(populated.find("users", limit=2)) == ["u1", "u2"]
    assert ids(populated.find("users", offset=1, limit=1)) == ["u2"]
    assert populated.find("users", offset=99) == []


@pytest.mark.parametrize("kwargs", [{"limit": -1}, {"offset": -1}])
def test_find_rejects_negative_limit_or_offset(populated, kwargs):
    with pytest.raises(ValueError, match="must not be negative"):
        populated.find("users", **kwargs)


def test_find_filters_apply_before_offset_and_limit(populated):
    docs = populated.find(
        "users",
        filter_dict={"role": "user"},
        filter_fn=lambda d: d["age"] >= 40,
        offset=1,
    )

    assert [d.id for d in docs] == ["u3"]


# --- update / delete ----------------------------------------------------------


def test_update_merges_by_default(populated):
    updated = populated.update("users", "u1", {"age": 37})

    assert updated.data == {"name": "ada", "role": "admin", "age": 37}
    assert populated.find_by_id("users", "u1").data["age"] == 37


def test_update_replace_with_merge_false(populated):
    updated = populated.update("users", "u1", {"name": "ada2"}, merge=False)

    assert updated.data == {"name": "ada2"}


def test_update_missing_document_returns_none(populated):
    assert populated.update("users", "nope", {"x": 1}) is None


# update() reads, merges and writes back; the read and the write are one
# transaction, so two merges of one document cannot both read the old version
# and drop each other's change (eDB#306).
@pytest.mark.parametrize("file_db", [True, False], ids=["file", "memory"])
def test_concurrent_merges_of_one_document_keep_both_changes(tmp_path, monkeypatch, file_db):
    path = str(tmp_path / "t.db") if file_db else ":memory:"
    store = DocumentStore(StorageEngine(path))
    store.insert("c", {"a": 0, "b": 0}, doc_id="x")
    first_read, second_started, second_read = (threading.Event() for _ in range(3))
    real_find_by_id = DocumentStore.find_by_id

    def find_by_id(self, collection, doc_id):
        doc = real_find_by_id(self, collection, doc_id)
        if not first_read.is_set():
            # Let the second update read before this one writes, if it can:
            # wait until it has started, then for its read. With the fix it
            # cannot read yet (it waits for the lock), so the second wait times
            # out; without it, the second update reads the old version here.
            first_read.set()
            assert second_started.wait(timeout=5)
            second_read.wait(timeout=1)
        else:
            second_read.set()
        return doc

    monkeypatch.setattr(DocumentStore, "find_by_id", find_by_id)
    errors = []

    def update(data, started=None):
        if started is not None:
            started.set()
        try:
            store.update("c", "x", data)
        except Exception as e:
            errors.append(e)

    first = threading.Thread(target=update, args=({"a": 1},))
    first.start()
    assert first_read.wait(timeout=5)
    second = threading.Thread(target=update, args=({"b": 2}, second_started))
    second.start()
    first.join(timeout=10)
    second.join(timeout=10)
    assert errors == []
    monkeypatch.undo()
    assert store.find_by_id("c", "x").data == {"a": 1, "b": 2}
    if file_db:
        # Committed, so a new connection to the file reads both changes.
        assert DocumentStore(StorageEngine(path)).find_by_id("c", "x").data == {"a": 1, "b": 2}


def test_update_inside_a_transaction_is_kept_or_rolled_back_with_it():
    db = Database(":memory:")
    db.docs.insert("c", {"a": 0}, doc_id="x")
    with db.transaction():
        db.docs.update("c", "x", {"a": 1})
    assert db.docs.find_by_id("c", "x").data == {"a": 1}
    with pytest.raises(RuntimeError), db.transaction():
        db.docs.update("c", "x", {"a": 2})
        raise RuntimeError("abort")
    assert db.docs.find_by_id("c", "x").data == {"a": 1}


def test_a_failed_update_leaves_no_transaction_open(populated):
    with pytest.raises(TypeError):
        populated.update("users", "u1", {"bad": object()})  # not JSON-serializable
    assert not populated._e.conn.in_transaction
    assert populated.update("users", "u1", {"age": 41}).data["age"] == 41


def test_an_interrupted_update_leaves_no_transaction_open(tmp_path, monkeypatch):
    # A KeyboardInterrupt is not an Exception: it must still roll the update's
    # transaction back, or every later write on the connection is lost (eDB#267).
    path = str(tmp_path / "t.db")
    store = DocumentStore(StorageEngine(path))
    store.insert("c", {"a": 0}, doc_id="x")

    def interrupted(self, collection, doc_id):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(DocumentStore, "find_by_id", interrupted)
        with pytest.raises(KeyboardInterrupt):
            store.update("c", "x", {"a": 1})
    assert not store._e.conn.in_transaction
    store.insert("c", {"a": 2}, doc_id="y")
    # Saved, so another connection sees it.
    assert DocumentStore(StorageEngine(path)).find_by_id("c", "y").data == {"a": 2}


def test_delete_reports_whether_a_row_existed(populated):
    assert populated.delete("users", "u1") is True
    assert populated.find_by_id("users", "u1") is None
    assert populated.delete("users", "u1") is False


# --- count / drop -------------------------------------------------------------


def test_count_plain_and_filtered(populated):
    assert populated.count("users") == 3
    assert populated.count("users", filter_dict={"role": "user"}) == 2
    assert populated.count("users", filter_dict={"role": "ghost"}) == 0
    assert populated.count("empty") == 0


def test_drop_collection_removes_documents_and_collection(populated):
    populated.drop_collection("users")

    assert populated.count("users") == 0
    assert populated.find("users") == []
    assert "users" not in populated.list_collections()
    # The other collection is untouched.
    assert populated.count("logs") == 1


def test_drop_missing_collection_is_silent(store):
    store.drop_collection("never-existed")
    assert store.list_collections() == []


# --- Document dataclass --------------------------------------------------------


def test_document_model_dump_shape():
    doc = Document(id="d", collection="c", data={"k": "v"}, created_at=123.5)

    assert doc.model_dump() == {
        "id": "d",
        "collection": "c",
        "data": {"k": "v"},
        "created_at": 123.5,
    }


# --- re-insert keeps its place (eDB#228) -------------------------------------


def test_reinserting_a_document_keeps_its_place_in_find(store):
    for doc_id in ("d1", "d2", "d3", "d4", "d5", "d6"):
        store.insert("c", {"v": doc_id}, doc_id=doc_id)

    assert [d.id for d in store.find("c")] == ["d1", "d2", "d3", "d4", "d5", "d6"]

    # An update keeps the place (UPDATE); a re-insert must too (upsert).
    store.update("c", "d2", {"v": "d2-new"})
    assert [d.id for d in store.find("c")] == ["d1", "d2", "d3", "d4", "d5", "d6"]

    store.insert("c", {"v": "d2-again"}, doc_id="d2")
    assert [d.id for d in store.find("c")] == ["d1", "d2", "d3", "d4", "d5", "d6"]
    assert store.find_by_id("c", "d2").data == {"v": "d2-again"}


def test_paging_does_not_skip_or_repeat_across_a_reinsert(store):
    for doc_id in ("d1", "d2", "d3", "d4", "d5", "d6"):
        store.insert("c", {"v": doc_id}, doc_id=doc_id)

    first = [d.id for d in store.find("c", limit=2, offset=0)]
    assert first == ["d1", "d2"]
    store.insert("c", {"v": "d1-again"}, doc_id="d1")
    pages = [first]
    pages.append([d.id for d in store.find("c", limit=2, offset=2)])
    pages.append([d.id for d in store.find("c", limit=2, offset=4)])
    assert [d for page in pages for d in page] == ["d1", "d2", "d3", "d4", "d5", "d6"]
# --- created_at ------------------------------------------------------------------


def test_created_at_is_the_insert_time_on_every_read(store, monkeypatch):
    # A controlled clock, not the wall clock: every call returns a new value, so a
    # read that recomputed created_at instead of loading the stored one would come
    # back 2000.0 and fail. Against the real clock the insert and the reads can
    # land in the same tick and such a regression would pass unnoticed.
    clock = itertools.count(1000.0, 1000.0)
    monkeypatch.setattr("edb.core.document._time.time", lambda: next(clock))

    inserted = store.insert("notes", {"t": "a"}, doc_id="n1")
    assert inserted.created_at == 1000.0

    first = store.find_by_id("notes", "n1")
    assert first.created_at == 1000.0
    assert store.find_by_id("notes", "n1") == first
    assert store.find("notes")[0].created_at == 1000.0


def test_reinsert_keeps_its_place_but_takes_a_new_created_at(store, monkeypatch):
    # Where #228 (keep the rowid on re-insert) meets #129 (store created_at):
    # the upsert must leave the row where it was *and* refresh created_at,
    # because that is the value insert() hands back to the caller.
    clock = itertools.count(1000.0, 1000.0)
    monkeypatch.setattr("edb.core.document._time.time", lambda: next(clock))

    first = store.insert("c", {"v": 1}, doc_id="d1")
    store.insert("c", {"v": 2}, doc_id="d2")
    assert first.created_at == 1000.0

    again = store.insert("c", {"v": 3}, doc_id="d1")

    assert [d.id for d in store.find("c")] == ["d1", "d2"]  # place kept
    stored = store.find_by_id("c", "d1")
    assert stored.data == {"v": 3}
    assert stored.created_at == again.created_at  # what insert() returned
    assert stored.created_at != first.created_at  # and it moved on


def test_update_keeps_created_at(store, monkeypatch):
    clock = itertools.count(1000.0, 1000.0)
    monkeypatch.setattr("edb.core.document._time.time", lambda: next(clock))
    store.insert("notes", {"t": "a"}, doc_id="n1")

    assert store.update("notes", "n1", {"t": "b"}).created_at == 1000.0
    assert store.update("notes", "n1", {"t": "c"}, merge=False).created_at == 1000.0
    assert store.find_by_id("notes", "n1").created_at == 1000.0


def test_table_without_created_at_column_is_migrated():
    engine = StorageEngine(":memory:")
    # The _documents layout before created_at was stored.
    engine.execute(
        "CREATE TABLE _documents (doc_id TEXT NOT NULL, collection TEXT NOT NULL,"
        " data TEXT NOT NULL, PRIMARY KEY (doc_id, collection))"
    )
    engine.execute(
        "INSERT INTO _documents (doc_id, collection, data) VALUES ('old', 'c', '{\"v\": 1}')"
    )

    store = DocumentStore(engine)

    old = store.find_by_id("c", "old")
    assert old.data == {"v": 1}
    assert old.created_at is None
    new = store.insert("c", {"v": 2}, doc_id="new")
    assert store.find_by_id("c", "new").created_at == new.created_at
    engine.close()


def test_migration_survives_another_process_adding_the_column(monkeypatch):
    # Two processes can open a pre-migration database at once: both read the old
    # layout, and the loser's ALTER TABLE fails as a duplicate column. Opening the
    # store must not depend on winning that race.
    engine = StorageEngine(":memory:")
    engine.execute(
        "CREATE TABLE _documents (doc_id TEXT NOT NULL, collection TEXT NOT NULL,"
        " data TEXT NOT NULL, PRIMARY KEY (doc_id, collection))"
    )

    real_fetchall = engine.fetchall
    seen: list[str] = []

    def racing_fetchall(sql, params=()):
        rows = real_fetchall(sql, params)
        if "table_info" in sql and not seen:
            seen.append(sql)
            # The other process wins between our PRAGMA and our ALTER.
            engine.execute("ALTER TABLE _documents ADD COLUMN created_at REAL")
            engine.commit()
            return [r for r in rows if r["name"] != "created_at"]
        return rows

    monkeypatch.setattr(engine, "fetchall", racing_fetchall)

    store = DocumentStore(engine)  # must not raise

    assert seen, "the racing PRAGMA was never exercised"
    doc = store.insert("c", {"v": 1}, doc_id="d")
    assert store.find_by_id("c", "d").created_at == doc.created_at
    engine.close()
