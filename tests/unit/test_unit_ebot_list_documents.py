""""list documents in logs" finds every document of logs."""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.mark.parametrize(
    "text",
    [
        "list documents in logs",
        "Show me all the documents from logs;",
        "find documents in the collection logs",
    ],
)
def test_the_collection_is_listed(text):
    query = NLQueryTranslator().translate(text).translated_query
    assert query == {"type": "document", "action": "find", "collection": "logs"}


@pytest.mark.parametrize("text", ["show documents", "list documents in logs where a=1"])
def test_other_text_is_read_as_before(text):
    query = NLQueryTranslator().translate(text).translated_query
    assert query == {"type": "sql", "action": "select", "table": "documents"}


def test_a_long_run_of_spaces_stays_linear():
    NLQueryTranslator().translate("list documents in" + " " * 100_000 + "!")
