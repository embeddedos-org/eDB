""""show table users" selects from users."""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.mark.parametrize(
    ("text", "table"),
    [
        ("show table users", "users"),
        ("Show me the table Users", "Users"),
        ("list table users", "users"),
        ("show the users table", "users"),
        ("show table", "table"),
        ("show tablets", "tablets"),
    ],
)
def test_the_name_after_table(text, table):
    query = NLQueryTranslator().translate(text).translated_query
    assert query == {"type": "sql", "action": "select", "table": table}


def test_show_tables_still_lists_them():
    query = NLQueryTranslator().translate("show tables").translated_query
    assert query["action"] == "raw"
