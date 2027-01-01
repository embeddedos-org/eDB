# SPDX-License-Identifier: MIT
"""eBot does not read "show users-archive" as the table users.

The select and count rules took the run of word characters after the verb as
the table, so a name that goes on after a hyphen, dot, colon, at-sign or
slash was cut at that character and the query ran on another table.
"""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.fixture
def t() -> NLQueryTranslator:
    return NLQueryTranslator()


@pytest.mark.parametrize(
    "text",
    [
        "show users-archive",
        "count users-archive",
        "how many users.old",
        "list users/2",
        "show users:x",
    ],
)
def test_a_longer_name_is_not_its_first_word(t: NLQueryTranslator, text: str) -> None:
    q = t.translate(text).translated_query
    assert q is None or "users" not in (q.get("table"), q.get("collection")), q


@pytest.mark.parametrize("text", ["count users-archive", "how many users.old"])
def test_a_longer_name_is_not_counted_as_a_known_table(t: NLQueryTranslator, text: str) -> None:
    # With the table names as context, count picks the SQL table users.
    q = t.translate(text, context={"tables": ["users"]}).translated_query
    assert q is None or q.get("table") != "users", q


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("show users", "select"),
        ("show users.", "select"),
        ("how many users?", "count"),
        ("count the users", "count"),
        ("show all users", "select"),
    ],
)
def test_a_name_followed_by_punctuation_or_nothing_still_works(
    t: NLQueryTranslator, text: str, action: str
) -> None:
    q = t.translate(text).translated_query
    assert q is not None
    assert q["action"] == action
    # Without context, count counts a document collection of that name.
    assert "users" in (q.get("table"), q.get("collection"))
