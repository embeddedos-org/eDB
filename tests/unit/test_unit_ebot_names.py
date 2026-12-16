"""eBot takes the name after filler words, and counts a table as a table (eDB#384).

The rule-based translator took the first word after the verb as the name, so
"Show me all users" queried a table called `me`, and `count`/`how many` always
counted a document collection, so "how many users" answered 0 for a SQL table
of users.
"""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.fixture
def t():
    return NLQueryTranslator()


@pytest.mark.parametrize(
    ("text", "table"),
    [
        ("Show me all users", "users"),
        ("show me users", "users"),
        ("list the users", "users"),
        ("get every order", "order"),
        ("display all from orders", "orders"),
        ("show all users", "users"),
        ("show users", "users"),
        ("find products", "products"),
    ],
)
def test_select_skips_filler_words(t, text, table):
    assert t.translate(text).translated_query == {"type": "sql", "action": "select", "table": table}


@pytest.mark.parametrize("text", ["show all", "show me", "list the", "show !users", "count *"])
def test_only_filler_words_is_not_a_select(t, text):
    # It used to select from a table called "all", "me" or "the"; a name has
    # to be a word right after the verb (and any filler words).
    result = t.translate(text)
    assert result.translated_query is None
    assert result.error.startswith("Could not understand the query")


@pytest.mark.parametrize("text", ["count all orders", "how many orders", "how many of the orders"])
def test_count_skips_filler_words(t, text):
    assert t.translate(text).translated_query == {
        "type": "document",
        "action": "count",
        "collection": "orders",
    }


def test_count_of_a_known_table_is_a_sql_count(t):
    context = {"tables": ["users", "orders"]}
    assert t.translate("how many users", context).translated_query == {
        "type": "sql",
        "action": "count",
        "table": "users",
    }
    # A name that is not a table is still a document collection.
    assert t.translate("how many events", context).translated_query["type"] == "document"


def test_without_context_count_is_a_document_count_as_before(t):
    assert t.translate("count users").translated_query["type"] == "document"


def test_the_rules_before_select_still_win(t):
    assert t.translate("find in logs where user = Ada").translated_query["action"] == "find"
    assert t.translate("get key config:theme").translated_query["action"] == "get"
    assert t.translate("list tables").translated_query["action"] == "raw"


def test_a_long_run_of_filler_words_is_read_once(t):
    # Each word is matched once, so this is linear (eDB#332); it would also
    # finish with a backtracking pattern, but must give the right name.
    text = "show " + "the " * 20000 + "users"
    assert t.translate(text).translated_query["table"] == "users"


def test_a_table_name_matches_whatever_its_case(t):
    # SQLite table names ignore case, so "Users" is the table "users", and the
    # query names it as the table is spelled.
    context = {"tables": ["users"]}
    assert t.translate("how many Users", context).translated_query == {
        "type": "sql",
        "action": "count",
        "table": "users",
    }
