"""FullTextSearch on a file: what a reopened database finds, and many threads.

The existing FTS tests use one open database, mostly ":memory:". An index's
fields live in _fts_meta and its documents in an FTS5 table, both on disk,
and FullTextSearch is built again on every open. These tests close and reopen
the file, as a restarted server does, and check that indexes, documents and
the checks create_index() makes all come back, that dropped and deleted data
stays gone, and that writes from several threads at once all land.
"""

import threading

import pytest

from edb.core.database import Database


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "fts.db")


@pytest.fixture
def seeded(path):
    with Database(path) as db:
        db.fts.create_index("articles", ["title", "body"])
        db.fts.index_document("articles", "a1", {"title": "Python tips", "body": "use venv"})
        db.fts.index_document("articles", "a2", {"title": "Rust tips", "body": "use cargo"})
    return path


def _ids(db, query, index="articles"):
    return sorted(r.doc_id for r in db.fts.search(index, query, limit=100))


def test_indexes_and_documents_are_found_after_a_reopen(seeded):
    with Database(seeded) as db:
        assert db.fts.list_indexes() == ["articles"]
        assert _ids(db, "tips") == ["a1", "a2"]
        result = db.fts.search("articles", "venv")[0]
        assert result.fields == {"title": "Python tips", "body": "use venv"}


def test_creating_the_same_index_again_after_a_reopen_keeps_its_documents(seeded):
    with Database(seeded) as db:
        db.fts.create_index("articles", ["title", "body"])
        assert db.fts.list_indexes() == ["articles"]
        assert _ids(db, "tips") == ["a1", "a2"]


def test_other_fields_are_still_refused_after_a_reopen(seeded):
    with Database(seeded) as db, pytest.raises(ValueError, match="already exists with fields"):
        db.fts.create_index("articles", ["title"])


def test_a_name_differing_only_in_case_is_still_refused_after_a_reopen(seeded):
    with Database(seeded) as db, pytest.raises(ValueError, match="only in case"):
        db.fts.create_index("Articles", ["title", "body"])


def test_a_reindexed_document_is_replaced_on_disk(seeded):
    with Database(seeded) as db:
        db.fts.index_document("articles", "a1", {"title": "Go tips", "body": "use modules"})
    with Database(seeded) as db:
        assert _ids(db, "python") == []
        assert _ids(db, "modules") == ["a1"]
        assert _ids(db, "tips") == ["a1", "a2"]


def test_a_deleted_document_stays_deleted_after_a_reopen(seeded):
    with Database(seeded) as db:
        assert db.fts.delete_document("articles", "a1") is True
    with Database(seeded) as db:
        assert _ids(db, "tips") == ["a2"]
        assert db.fts.delete_document("articles", "a1") is False


def test_a_dropped_index_and_its_table_stay_gone_after_a_reopen(seeded):
    with Database(seeded) as db:
        db.fts.drop_index("articles")
    with Database(seeded) as db:
        assert db.fts.list_indexes() == []
        assert db.fts.search("articles", "tips") == []
        assert not db.engine.table_exists("_fts_articles")
        # The name is free again, with other fields and no old documents.
        db.fts.create_index("articles", ["body"])
        assert _ids(db, "venv") == []


def test_a_document_indexed_inside_an_unfinished_transaction_is_not_on_disk(seeded):
    db = Database(seeded)
    db.engine.execute("BEGIN")
    db.fts.index_document("articles", "a3", {"title": "Zig tips", "body": "use build"})
    assert _ids(db, "zig") == ["a3"]
    # Closing with the transaction still open rolls it back.
    db.close()
    with Database(seeded) as reopened:
        assert _ids(reopened, "zig") == []
        assert _ids(reopened, "tips") == ["a1", "a2"]


def test_documents_indexed_from_many_threads_all_land(seeded):
    db = Database(seeded)
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def index(n):
        try:
            barrier.wait()
            for i in range(10):
                db.fts.index_document(
                    "articles", f"t{n}-{i}", {"title": "threaded", "body": f"w{n}"}
                )
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=index, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    db.close()

    assert errors == []
    with Database(seeded) as reopened:
        assert _ids(reopened, "threaded") == sorted(
            f"t{n}-{i}" for n in range(4) for i in range(10)
        )


def test_the_same_index_created_from_many_threads_is_recorded_once(path):
    db = Database(path)
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def create():
        try:
            barrier.wait()
            db.fts.create_index("shared", ["body"])
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=create) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    db.close()

    assert errors == []
    with Database(path) as reopened:
        assert reopened.fts.list_indexes() == ["shared"]
        reopened.fts.index_document("shared", "d", {"body": "hello"})
        assert _ids(reopened, "hello", index="shared") == ["d"]
