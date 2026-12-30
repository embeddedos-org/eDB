"""FullTextSearch: non-ASCII text, FTS5 query syntax and result order.

The existing FTS tests search plain English words, check which documents
match as a set, and cover malformed queries. Nothing pins what a caller of
search() relies on beyond that: that words in other scripts are found
without regard to case or accents, that prefix, column, phrase and boolean
queries reach FTS5 unchanged, that results come best match first with the
score falling, and that a value that is not a string is found by its text.
"""

import pytest

from edb.core.database import Database


@pytest.fixture
def fts():
    db = Database(":memory:")
    db.fts.create_index("n", ["title", "body"])
    yield db.fts
    db.close()


def _ids(fts, query, **kwargs):
    return [r.doc_id for r in fts.search("n", query, **kwargs)]


@pytest.mark.parametrize(
    ("stored", "query"),
    [
        ("Москва", "москва"),
        ("москва", "москва".upper()),
        ("Ελλάδα", "ΕΛΛΆΔΑ"),
        ("PYTHON", "python"),
    ],
)
def test_words_in_any_script_are_found_regardless_of_case(fts, stored, query):
    fts.index_document("n", "d", {"title": stored, "body": ""})
    fts.index_document("n", "other", {"title": "unrelated", "body": ""})
    assert _ids(fts, query) == ["d"]


@pytest.mark.parametrize(
    ("stored", "query"),
    [("Café culture", "cafe"), ("in München", "munchen"), ("naive", "naïve")],
)
def test_accents_are_ignored_both_ways(fts, stored, query):
    fts.index_document("n", "d", {"title": stored, "body": ""})
    assert _ids(fts, query) == ["d"]


def test_cjk_and_emoji_tokens_are_found_and_returned_unchanged(fts):
    fts.index_document("n", "d", {"title": "東京 tower", "body": "emoji 🙂 here"})
    results = fts.search("n", "東京")
    assert [r.doc_id for r in results] == ["d"]
    assert results[0].fields == {"title": "東京 tower", "body": "emoji 🙂 here"}
    assert _ids(fts, "🙂") == ["d"]


def test_a_prefix_query_matches_longer_words_and_a_plain_word_does_not(fts):
    fts.index_document("n", "exact", {"title": "python", "body": ""})
    fts.index_document("n", "longer", {"title": "pythonic", "body": ""})
    assert sorted(_ids(fts, "pyth*")) == ["exact", "longer"]
    assert _ids(fts, "python") == ["exact"]


def test_a_column_filter_searches_only_that_field(fts):
    fts.index_document("n", "in-title", {"title": "kiwi", "body": "x"})
    fts.index_document("n", "in-body", {"title": "x", "body": "kiwi"})
    assert _ids(fts, "title:kiwi") == ["in-title"]
    assert _ids(fts, "body:kiwi") == ["in-body"]
    assert sorted(_ids(fts, "kiwi")) == ["in-body", "in-title"]


def test_a_phrase_query_needs_the_words_in_order(fts):
    fts.index_document("n", "d", {"title": "red apple pie", "body": ""})
    assert _ids(fts, '"red apple"') == ["d"]
    assert _ids(fts, '"apple red"') == []


def test_boolean_operators_reach_fts5(fts):
    fts.index_document("n", "both", {"title": "cat dog", "body": ""})
    fts.index_document("n", "cat", {"title": "cat", "body": ""})
    fts.index_document("n", "dog", {"title": "dog", "body": ""})
    assert sorted(_ids(fts, "cat OR dog")) == ["both", "cat", "dog"]
    assert _ids(fts, "cat AND dog") == ["both"]
    assert _ids(fts, "cat NOT dog") == ["cat"]


def test_results_come_best_match_first_with_falling_scores(fts):
    fts.index_document("n", "once", {"title": "python", "body": "many other words in this one"})
    fts.index_document("n", "thrice", {"title": "python python python", "body": "x"})
    fts.index_document("n", "none", {"title": "ruby", "body": "x"})
    results = fts.search("n", "python")
    assert [r.doc_id for r in results] == ["thrice", "once"]
    assert results[0].score > results[1].score > 0


def test_a_limit_of_one_returns_the_best_match(fts):
    fts.index_document("n", "once", {"title": "python", "body": "many other words in this one"})
    fts.index_document("n", "thrice", {"title": "python python python", "body": "x"})
    assert _ids(fts, "python", limit=1) == ["thrice"]


def test_values_that_are_not_strings_are_found_by_their_text(fts):
    fts.index_document("n", "int", {"title": "numbers", "body": 42})
    fts.index_document("n", "float", {"title": "ratio", "body": 2.5})
    fts.index_document("n", "bool", {"title": "flag", "body": True})
    assert _ids(fts, "42") == ["int"]
    assert _ids(fts, "true") == ["bool"]
    assert _ids(fts, '"2.5"') == ["float"]
    assert fts.search("n", "42")[0].fields == {"title": "numbers", "body": "42"}
