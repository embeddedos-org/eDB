# SPDX-License-Identifier: MIT
"""An eBot insert pair with nothing after its "=" is refused.

"insert name=, age=36 into users" silently dropped name, and
"insert name= age=36 into users" stored the text "age=36" as name.
"""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.fixture
def t() -> NLQueryTranslator:
    return NLQueryTranslator()


@pytest.mark.parametrize(
    "text",
    [
        "insert name= age=36 into users",
        "insert name=, age=36 into users",
        "insert age=36, name= into users",
    ],
)
def test_a_pair_without_a_value_is_refused(t: NLQueryTranslator, text: str) -> None:
    r = t.translate(text)
    assert r.translated_query is None
    assert r.error is not None and "'name=' has no value" in r.error


@pytest.mark.parametrize(
    ("text", "data"),
    [
        ("insert name= Ada into users", {"name": "Ada"}),
        ("insert a=x=y into t", {"a": "x=y"}),
        ("insert name=Ada, age=36 into users", {"name": "Ada", "age": "36"}),
    ],
)
def test_pairs_with_values_still_insert(t: NLQueryTranslator, text: str, data: dict) -> None:
    q = t.translate(text).translated_query
    assert q is not None
    assert q["action"] == "insert"
    assert q["data"] == data
