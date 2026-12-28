""""count rows in users" counts users, not a collection called rows."""

import pytest

from edb.ebot.translator import NLQueryTranslator

TABLES = {"tables": ["users", "rows"]}


@pytest.mark.parametrize(
    "text",
    [
        "count rows in users",
        "count the rows in the users table",
        "Count all records in table users",
        "how many entries are there in users",
        "how many rows are in users",
    ],
)
def test_the_table_after_in_is_counted(text):
    query = NLQueryTranslator().translate(text, TABLES).translated_query
    assert query == {"type": "sql", "action": "count", "table": "users"}


def test_a_collection_is_counted_too():
    query = NLQueryTranslator().translate("how many documents in logs", TABLES).translated_query
    assert query == {"type": "document", "action": "count", "collection": "logs"}


@pytest.mark.parametrize("text", ["count rows", "how many rows are there"])
def test_a_table_really_called_rows_can_still_be_counted(text):
    query = NLQueryTranslator().translate(text, TABLES).translated_query
    assert query == {"type": "sql", "action": "count", "table": "rows"}


def test_a_long_run_of_spaces_stays_linear():
    NLQueryTranslator().translate("count rows" + " " * 100_000 + "!")
