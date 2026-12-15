"""
tests/unit/test_unit_fts.py — eDB full-text search unit tests
SPDX-License-Identifier: MIT  Copyright (c) 2026 EmbeddedOS Foundation

Exercises src/edb/core/fts.py (FullTextSearch over SQLite FTS5, eDB#88):
index creation and listing, document indexing, ranked search, the
missing-index and malformed-query paths, re-index replacement,
deletion, and index dropping. Fresh tests written against the current
source; tests_backup/test_fts.py (never collected — pyproject sets
testpaths = ["tests"]) served as an oracle for intent only.
"""

import threading

import pytest

from edb.core.engine import StorageEngine
from edb.core.fts import FTSQueryError, FullTextSearch, SearchResult


@pytest.fixture
def fts(engine):
    return FullTextSearch(engine)


@pytest.fixture
def articles(fts):
    fts.create_index("articles", ["title", "body"])
    return fts


class TestIndexLifecycle:
    def test_list_indexes_empty_on_fresh_engine(self, fts):
        assert fts.list_indexes() == []

    def test_create_and_list_indexes(self, fts):
        fts.create_index("articles", ["title", "body"])
        fts.create_index("notes", ["text"])
        assert fts.list_indexes() == ["articles", "notes"]

    def test_create_index_twice_keeps_single_entry(self, fts):
        fts.create_index("articles", ["title"])
        fts.create_index("articles", ["title"])
        assert fts.list_indexes() == ["articles"]

    def test_create_index_with_different_fields_is_rejected(self, articles):
        with pytest.raises(ValueError, match="already exists"):
            articles.create_index("articles", ["title"])
        articles.index_document("articles", "1", {"title": "kept", "body": "intact"})
        assert [r.doc_id for r in articles.search("articles", "intact")] == ["1"]

    def test_drop_index_removes_it_from_listing(self, articles):
        articles.drop_index("articles")
        assert articles.list_indexes() == []

    def test_drop_index_removes_meta_so_search_returns_empty(self, articles):
        articles.index_document("articles", "1", {"title": "Python", "body": "code"})
        articles.drop_index("articles")
        assert articles.search("articles", "Python") == []

    def test_drop_missing_index_does_not_raise(self, fts):
        fts.drop_index("never_existed")
        assert fts.list_indexes() == []


class TestNameValidation:
    @pytest.mark.parametrize("name", ["my-index", "a b", "", "docs WHERE doc_id = ? OR 1 --"])
    def test_invalid_index_name_is_rejected(self, fts, name):
        with pytest.raises(ValueError, match="Invalid index name"):
            fts.create_index(name, ["title"])
        assert fts.list_indexes() == []

    @pytest.mark.parametrize("field", ["my-field", "a b", "1st", "title) --"])
    def test_invalid_field_name_is_rejected(self, fts, field):
        with pytest.raises(ValueError, match="Invalid field name"):
            fts.create_index("articles", [field])
        assert fts.list_indexes() == []

    def test_crafted_index_name_cannot_delete_other_documents(self, articles):
        articles.index_document("articles", "1", {"title": "kept", "body": "x"})
        with pytest.raises(ValueError, match="Invalid index name"):
            articles.delete_document("articles WHERE doc_id = ? OR 1 --", "nope")
        assert [r.doc_id for r in articles.search("articles", "kept")] == ["1"]


class TestIndexing:
    def test_index_document_on_missing_index_raises(self, fts):
        with pytest.raises(ValueError, match="does not exist"):
            fts.index_document("missing", "1", {"title": "x"})

    def test_missing_fields_default_to_empty_string(self, articles):
        articles.index_document("articles", "1", {"title": "Only Title"})
        results = articles.search("articles", "Title")
        assert len(results) == 1
        assert results[0].fields == {"title": "Only Title", "body": ""}

    def test_none_fields_are_indexed_as_empty_text(self, articles):
        articles.index_document("articles", "1", {"title": "Only Title", "body": None})
        results = articles.search("articles", "Title")
        assert len(results) == 1
        assert results[0].fields == {"title": "Only Title", "body": ""}

    def test_none_field_does_not_match_a_search_for_none(self, articles):
        articles.index_document("articles", "1", {"title": "Hello", "body": None})
        articles.index_document("articles", "2", {"title": None, "body": "world"})
        assert articles.search("articles", "none") == []
        assert articles.search("articles", "body:None") == []

    def test_falsy_values_other_than_none_are_still_indexed(self, articles):
        articles.index_document("articles", "1", {"title": 0, "body": False})
        assert [r.doc_id for r in articles.search("articles", "title:0")] == ["1"]
        assert [r.doc_id for r in articles.search("articles", "False")] == ["1"]

    def test_reindexing_same_doc_replaces_rather_than_duplicates(self, articles):
        articles.index_document("articles", "1", {"title": "Draft", "body": "alpha"})
        articles.index_document("articles", "1", {"title": "Final", "body": "omega"})
        assert articles.search("articles", "alpha") == []
        results = articles.search("articles", "omega")
        assert len(results) == 1
        assert results[0].fields["title"] == "Final"


class TestSearch:
    def test_search_returns_matching_docs_with_fields_and_score(self, articles):
        articles.index_document(
            "articles", "1", {"title": "Python Programming", "body": "Learn Python basics"}
        )
        articles.index_document(
            "articles", "2", {"title": "Database Design", "body": "SQL and NoSQL patterns"}
        )
        articles.index_document(
            "articles", "3", {"title": "Python Advanced", "body": "Async and concurrency"}
        )
        results = articles.search("articles", "Python")
        assert {r.doc_id for r in results} == {"1", "3"}
        for r in results:
            assert isinstance(r, SearchResult)
            assert set(r.fields) == {"title", "body"}
            assert r.score >= 0

    def test_search_no_match_returns_empty(self, articles):
        articles.index_document("articles", "1", {"title": "Hello World", "body": "hi"})
        assert articles.search("articles", "nonexistent") == []

    def test_search_on_missing_index_returns_empty(self, fts):
        assert fts.search("missing_index", "query") == []

    def test_malformed_query_raises_value_error(self, articles):
        # It returned [], the same as no match (eDB#413).
        articles.index_document("articles", "1", {"title": "Hello", "body": "world"})
        with pytest.raises(FTSQueryError, match="refused query"):
            articles.search("articles", '"unclosed')

    def test_search_respects_limit(self, articles):
        for i in range(5):
            articles.index_document(
                "articles", str(i), {"title": f"Python part {i}", "body": "Python"}
            )
        assert len(articles.search("articles", "Python", limit=2)) == 2


class TestFieldNamesThatAreSqlKeywords:
    """A field such as "from" or "order" passes name validation, so it must work.

    The names went into the SELECT unquoted, so every search on such an index
    hit a syntax error, which search() turns into an empty result.
    """

    @pytest.mark.parametrize(
        "fields",
        [
            ["from", "subject", "body"],
            ["title", "order"],
            ["group", "select", "where"],
            ["limit"],
        ],
    )
    def test_search_finds_documents(self, fts, fields):
        fts.create_index("mail", fields)
        fts.index_document("mail", "1", {f: f"hello {f}" for f in fields})
        fts.index_document("mail", "2", {f: "other text" for f in fields})
        results = fts.search("mail", "hello")
        assert [r.doc_id for r in results] == ["1"]
        assert results[0].fields == {f: f"hello {f}" for f in fields}

    def test_column_filter_on_keyword_field(self, fts):
        fts.create_index("mail", ["from", "subject"])
        fts.index_document("mail", "1", {"from": "alice", "subject": "lunch"})
        fts.index_document("mail", "2", {"from": "bob", "subject": "alice says hi"})
        assert [r.doc_id for r in fts.search("mail", '"from": alice')] == ["1"]

    def test_delete_and_drop_on_keyword_fields(self, fts):
        fts.create_index("mail", ["from"])
        fts.index_document("mail", "1", {"from": "alice"})
        assert fts.delete_document("mail", "1") is True
        assert fts.search("mail", "alice") == []
        fts.drop_index("mail")
        assert fts.list_indexes() == []


class TestDeleteDocument:
    def test_delete_returns_true_then_false(self, articles):
        articles.index_document("articles", "1", {"title": "Python", "body": "code"})
        assert articles.delete_document("articles", "1") is True
        assert articles.delete_document("articles", "1") is False

    def test_deleted_document_no_longer_searchable(self, articles):
        articles.index_document("articles", "1", {"title": "Python", "body": "code"})
        articles.delete_document("articles", "1")
        assert articles.search("articles", "Python") == []

    def test_delete_on_a_missing_index_raises(self, fts):
        with pytest.raises(ValueError, match="does not exist"):
            fts.delete_document("never_existed", "1")


# SQLite table names ignore case but index names do not, so "Articles" and
# "articles" mapped to one _fts_ table, and a call on either name reached the
# other index's documents (eDB#307).
class TestNamesDifferingOnlyInCase:
    @pytest.fixture
    def upper(self, fts):
        fts.create_index("Articles", ["title"])
        fts.index_document("Articles", "a1", {"title": "sqlite tips"})
        return fts

    def found(self, fts):
        return [r.doc_id for r in fts.search("Articles", "sqlite")]

    @pytest.mark.parametrize("fields", [["title"], ["body", "author"]])
    def test_create_index_is_refused(self, upper, fields):
        with pytest.raises(ValueError, match="only in case"):
            upper.create_index("articles", fields)
        assert upper.list_indexes() == ["Articles"]
        assert self.found(upper) == ["a1"]

    def test_creating_the_same_name_again_still_works(self, upper):
        upper.create_index("Articles", ["title"])
        assert upper.list_indexes() == ["Articles"]

    def test_drop_index_leaves_the_other_index_alone(self, upper):
        with pytest.raises(ValueError, match="same table"):
            upper.drop_index("articles")
        assert upper.list_indexes() == ["Articles"]
        assert self.found(upper) == ["a1"]

    def test_delete_document_leaves_the_other_index_alone(self, upper):
        with pytest.raises(ValueError, match="does not exist"):
            upper.delete_document("articles", "a1")
        assert self.found(upper) == ["a1"]

    # A database written before eDB#307 can record both names for one table.
    # Changing either would change both, so drop and delete refuse.
    @pytest.fixture
    def recorded_twice(self, upper):
        upper._e.execute(
            "INSERT INTO _fts_meta (index_name, fields) VALUES ('articles', '[\"title\"]')"
        )
        upper._e.commit()
        return upper

    @pytest.mark.parametrize("name", ["Articles", "articles"])
    def test_every_call_refuses_names_recorded_for_one_table(self, recorded_twice, name):
        for call in (
            lambda: recorded_twice.drop_index(name),
            lambda: recorded_twice.delete_document(name, "a1"),
            lambda: recorded_twice.index_document(name, "a1", {"title": "replaced"}),
            lambda: recorded_twice.search(name, "sqlite"),
        ):
            with pytest.raises(ValueError, match="same table"):
                call()
        assert recorded_twice.list_indexes() == ["Articles", "articles"]
        rows = recorded_twice._e.execute("SELECT doc_id, title FROM _fts_Articles").fetchall()
        assert [(r["doc_id"], r["title"]) for r in rows] == [("a1", "sqlite tips")]

    def test_removing_one_recorded_name_lets_the_other_be_dropped(self, recorded_twice):
        recorded_twice._e.execute("DELETE FROM _fts_meta WHERE index_name = 'articles'")
        recorded_twice._e.commit()
        recorded_twice.drop_index("Articles")
        assert recorded_twice.list_indexes() == []


class _Rows:
    """Rows already fetched, served like the cursor they came from."""

    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


# A table with no _fts_meta row, as a create_index() that failed between its
# CREATE and its metadata row could leave before it was one transaction (eDB#307).
class TestOrphanTable:
    @pytest.fixture
    def orphan(self, fts):
        fts._e.execute("CREATE VIRTUAL TABLE _fts_articles USING fts5(doc_id UNINDEXED, title)")
        fts._e.commit()
        return fts

    def test_drop_index_removes_it_and_the_name_can_be_created_again(self, orphan):
        orphan.drop_index("articles")
        rows = orphan._e.execute("SELECT name FROM sqlite_master WHERE name = '_fts_articles'")
        assert rows.fetchall() == []
        orphan.create_index("articles", ["body"])
        orphan.index_document("articles", "2", {"body": "new"})
        assert [r.doc_id for r in orphan.search("articles", "new")] == ["2"]


# create_index() and drop_index() each run in one write transaction (eDB#307).
class TestCreateIndexIsOneTransaction:
    def test_a_failed_create_leaves_no_table_behind(self, fts, monkeypatch):
        real_execute = StorageEngine.execute

        def execute(self, sql, params=()):
            if sql.startswith("INSERT OR REPLACE INTO _fts_meta"):
                raise RuntimeError("disk full")
            return real_execute(self, sql, params)

        with monkeypatch.context() as m:
            m.setattr(StorageEngine, "execute", execute)
            with pytest.raises(RuntimeError):
                fts.create_index("articles", ["title"])
        tables = fts._e.execute("SELECT name FROM sqlite_master WHERE name = '_fts_articles'")
        assert tables.fetchall() == []
        assert not fts._e.conn.in_transaction
        # So the name is free for a different set of fields.
        fts.create_index("articles", ["body"])
        fts.index_document("articles", "1", {"body": "kept"})
        assert [r.doc_id for r in fts.search("articles", "kept")] == ["1"]

    def test_a_failed_drop_leaves_the_index_in_place(self, articles, monkeypatch):
        articles.index_document("articles", "1", {"title": "kept", "body": "intact"})
        real_execute = StorageEngine.execute

        def execute(self, sql, params=()):
            if sql.startswith("DELETE FROM _fts_meta"):
                raise RuntimeError("disk full")
            return real_execute(self, sql, params)

        with monkeypatch.context() as m:
            m.setattr(StorageEngine, "execute", execute)
            with pytest.raises(RuntimeError):
                articles.drop_index("articles")
        assert articles.list_indexes() == ["articles"]
        assert [r.doc_id for r in articles.search("articles", "intact")] == ["1"]

    def test_a_failed_reindex_keeps_the_previous_document(self, articles, monkeypatch):
        articles.index_document("articles", "1", {"title": "original", "body": "text"})
        real_execute = StorageEngine.execute

        def execute(self, sql, params=()):
            if sql.startswith("INSERT INTO _fts_articles"):
                raise RuntimeError("disk full")
            return real_execute(self, sql, params)

        with monkeypatch.context() as m:
            m.setattr(StorageEngine, "execute", execute)
            with pytest.raises(RuntimeError):
                articles.index_document("articles", "1", {"title": "replacement", "body": "text"})
        assert [r.doc_id for r in articles.search("articles", "original")] == ["1"]
        assert not articles._e.conn.in_transaction

    def test_concurrent_creates_of_names_differing_in_case_record_one(self, tmp_path, monkeypatch):
        fts = FullTextSearch(StorageEngine(str(tmp_path / "t.db")))
        first_creating, second_started, second_checked = (threading.Event() for _ in range(3))
        real_execute = StorageEngine.execute

        def execute(self, sql, params=()):
            cur = real_execute(self, sql, params)
            if "COLLATE NOCASE" in sql and first_creating.is_set():
                # The second create's case check has run (and seen no clash).
                rows = cur.fetchall()
                second_checked.set()
                return _Rows(rows)
            if sql.startswith("CREATE VIRTUAL TABLE") and not first_creating.is_set():
                # Let the second create run its case check before this one is
                # recorded, if it can. With the fix it waits for the write lock.
                first_creating.set()
                assert second_started.wait(timeout=5)
                second_checked.wait(timeout=1)
            return cur

        monkeypatch.setattr(StorageEngine, "execute", execute)
        outcome = {}

        def create(name, started=None):
            if started is not None:
                started.set()
            try:
                fts.create_index(name, ["title"])
                outcome[name] = "created"
            except ValueError:
                outcome[name] = "refused"
            except Exception as e:
                outcome[name] = repr(e)

        first = threading.Thread(target=create, args=("Articles",))
        first.start()
        assert first_creating.wait(timeout=5)
        second = threading.Thread(target=create, args=("articles", second_started))
        second.start()
        first.join(timeout=10)
        second.join(timeout=10)
        monkeypatch.undo()
        assert outcome == {"Articles": "created", "articles": "refused"}
        assert fts.list_indexes() == ["Articles"]


# Inside Database.transaction(), FTS writes run in the caller's transaction:
# kept when it commits, undone when it rolls back.
class TestInsideACallersTransaction:
    @pytest.fixture
    def db(self):
        from edb.core.database import Database

        db = Database(":memory:")
        yield db
        db.close()

    def test_a_rolled_back_create_leaves_no_index(self, db):
        with pytest.raises(RuntimeError), db.transaction():
            db.fts.create_index("articles", ["title"])
            raise RuntimeError("abort")
        assert db.fts.list_indexes() == []
        assert not db.engine.conn.in_transaction

    def test_a_committed_block_keeps_index_and_document(self, db):
        with db.transaction():
            db.fts.create_index("articles", ["title"])
            db.fts.index_document("articles", "1", {"title": "kept"})
        assert [r.doc_id for r in db.fts.search("articles", "kept")] == ["1"]

    def test_rolled_back_delete_and_drop_keep_the_document(self, db):
        db.fts.create_index("articles", ["title"])
        db.fts.index_document("articles", "1", {"title": "kept"})
        with pytest.raises(RuntimeError), db.transaction():
            assert db.fts.delete_document("articles", "1") is True
            db.fts.drop_index("articles")
            raise RuntimeError("abort")
        assert [r.doc_id for r in db.fts.search("articles", "kept")] == ["1"]
        assert not db.engine.conn.in_transaction
