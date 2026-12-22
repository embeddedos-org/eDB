"""== is = in a where condition."""

import pytest

from edb.ebot.translator import NLQueryTranslator


def _query(text):
    return NLQueryTranslator().translate(text).translated_query


@pytest.mark.parametrize("operator", ["=", "==", " == ", " = "])
def test_find_and_delete(operator):
    assert _query(f"find t where a{operator}5")["filter"] == {"a": 5}
    assert str(_query(f"delete from t where a{operator}5")["where"]["a"]) == "5"


def test_a_quoted_value_may_start_with_an_equals_sign():
    assert _query("find t where a='=5'")["filter"] == {"a": "=5"}
    assert _query("find t where a=='=5'")["filter"] == {"a": "=5"}
