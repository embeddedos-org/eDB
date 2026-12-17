"""An index name cannot take a table that is not an index's own (eDB#444).

Index X lives in the table _fts_X, FTS5 keeps _fts_X_data, _idx, _content,
_docsize and _config beside it, and eDB keeps _fts_meta. A name that maps onto
one of those was accepted by create_index(), and drop_index() then dropped
part of another index.
"""

import pytest

from edb.core.fts import FullTextSearch

SHADOW_SUFFIXES = ["data", "idx", "content", "docsize", "config"]


@pytest.fixture
def fts(engine):
    store = FullTextSearch(engine)
    store.create_index("a", ["title"])
    store.index_document("a", "d1", {"title": "hello world"})
    return store


def _tables(fts):
    rows = fts._e.execute("SELECT name FROM sqlite_master WHERE name LIKE '\\_fts\\_%' ESCAPE '\\'")
    return sorted(row["name"] for row in rows.fetchall())


def _index_a_is_intact(fts):
    assert [r.doc_id for r in fts.search("a", "hello")] == ["d1"]
    fts.index_document("a", "d2", {"title": "hello again"})
    assert sorted(r.doc_id for r in fts.search("a", "hello")) == ["d1", "d2"]


@pytest.mark.parametrize("suffix", SHADOW_SUFFIXES)
def test_create_index_refuses_another_indexs_shadow_table(fts, suffix):
    with pytest.raises(ValueError, match=f"Index name 'a_{suffix}' cannot be used"):
        fts.create_index(f"a_{suffix}", ["title"])
    assert fts.list_indexes() == ["a"]
    _index_a_is_intact(fts)


@pytest.mark.parametrize("suffix", SHADOW_SUFFIXES)
def test_drop_index_refuses_another_indexs_shadow_table(fts, suffix):
    before = _tables(fts)
    with pytest.raises(ValueError, match=f"Index name 'a_{suffix}' cannot be used"):
        fts.drop_index(f"a_{suffix}")
    assert _tables(fts) == before
    _index_a_is_intact(fts)


def test_the_shadow_table_is_matched_whatever_the_names_case(fts):
    with pytest.raises(ValueError, match="cannot be used"):
        fts.drop_index("A_DATA")
    _index_a_is_intact(fts)


def test_meta_is_not_an_index_name(fts):
    with pytest.raises(ValueError, match="Index name 'meta' cannot be used"):
        fts.create_index("meta", ["title"])
    with pytest.raises(ValueError, match="Index name 'meta' cannot be used"):
        fts.drop_index("meta")
    assert fts.list_indexes() == ["a"]
    _index_a_is_intact(fts)


def test_a_name_with_a_shadow_ending_is_usable_when_no_index_owns_its_table(engine):
    fts = FullTextSearch(engine)
    fts.create_index("sensor_data", ["text"])
    fts.index_document("sensor_data", "1", {"text": "warm"})
    assert [r.doc_id for r in fts.search("sensor_data", "warm")] == ["1"]
    fts.create_index("sensor_data", ["text"])  # creating it again is still a no-op
    fts.drop_index("sensor_data")
    assert fts.list_indexes() == []
    assert _tables(fts) == ["_fts_meta"]


# A release before eDB#444 accepted these names and recorded them in _fts_meta.
@pytest.fixture
def recorded(fts):
    for name in ("a_data", "meta"):
        fts._e.execute(
            "INSERT INTO _fts_meta (index_name, fields) VALUES (?, ?)", (name, '["title"]')
        )
    fts._e.commit()
    return fts


@pytest.mark.parametrize("name", ["a_data", "meta"])
def test_drop_index_removes_a_name_recorded_before_the_fix_and_keeps_the_table(recorded, name):
    before = _tables(recorded)
    recorded.drop_index(name)
    assert name not in recorded.list_indexes()
    assert _tables(recorded) == before
    _index_a_is_intact(recorded)
    # Once the record is gone the name is refused like any other.
    with pytest.raises(ValueError, match="cannot be used"):
        recorded.drop_index(name)


@pytest.mark.parametrize("name", ["a_data", "meta"])
def test_create_index_still_refuses_a_name_recorded_before_the_fix(recorded, name):
    with pytest.raises(ValueError, match="cannot be used"):
        recorded.create_index(name, ["title"])
    _index_a_is_intact(recorded)

