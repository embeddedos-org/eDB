# SPDX-License-Identifier: MIT
"""An eBot insert's table name must end the query.

The insert rule took the first word after "into" (or "to") as the table and
ignored whatever followed, so "into users-archive" inserted into users,
"into users, age=36" dropped age, and "add age=37 to users where name=Ada"
inserted a new row instead of being refused.
"""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.fixture
def t() -> NLQueryTranslator:
    return NLQueryTranslator()


@pytest.mark.parametrize(
    "text",
    [
        "insert name=Ada into users-archive",
        "insert name=Ada into users, age=36",
        "add age=37 to users where name=Ada",
        "insert name=Ada into users.old",
    ],
)
def test_more_text_after_the_table_is_not_this_insert(t: NLQueryTranslator, text: str) -> None:
    r = t.translate(text)
    q = r.translated_query
    assert q is None or not (q.get("action") == "insert" and q.get("table") == "users"), q


@pytest.mark.parametrize(
    ("text", "table"),
    [
        ("insert name=Ada into users", "users"),
        ("insert name=Ada into users.", "users"),
        ("insert name=Ada into users;", "users"),
        ("add age=37 to people  ", "people"),
    ],
)
def test_a_table_at_the_end_still_inserts(t: NLQueryTranslator, text: str, table: str) -> None:
    q = t.translate(text).translated_query
    assert q is not None
    assert q["action"] == "insert"
    assert q["table"] == table
