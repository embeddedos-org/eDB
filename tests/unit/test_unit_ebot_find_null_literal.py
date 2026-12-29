# SPDX-License-Identifier: MIT
"""eBot reads an unquoted null in a find condition as JSON null.

true and false were already read as booleans, because the query text has no
other way to write one; null has no other way either, but stayed the text
"null", so "find users where deleted_at=null" never matched a null field.
"""

import pytest

from edb.core.database import Database
from edb.ebot.translator import NLQueryTranslator


@pytest.fixture
def t() -> NLQueryTranslator:
    return NLQueryTranslator()


def test_null_is_none(t: NLQueryTranslator) -> None:
    q = t.translate("find users where deleted_at=null").translated_query
    assert q is not None
    assert q["filter"] == {"deleted_at": None}


@pytest.mark.parametrize(
    "text", ["find users where deleted_at='null'", 'find users where deleted_at="null"']
)
def test_quoted_null_stays_text(t: NLQueryTranslator, text: str) -> None:
    q = t.translate(text).translated_query
    assert q is not None
    assert q["filter"] == {"deleted_at": "null"}


def test_the_translated_filter_finds_the_null_document(t: NLQueryTranslator) -> None:
    db = Database(":memory:")
    try:
        db.docs.insert("users", {"name": "a", "deleted_at": None}, doc_id="1")
        db.docs.insert("users", {"name": "b", "deleted_at": "2026-01-01"}, doc_id="2")
        q = t.translate("find users where deleted_at=null").translated_query
        assert [d.id for d in db.docs.find("users", q["filter"])] == ["1"]
    finally:
        db.close()
