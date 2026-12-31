""""count keys" counts the key-value store."""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.mark.parametrize("text", ["count keys", "Count all Keys", "how many keys are there"])
def test_keys_are_the_key_value_store(text):
    assert NLQueryTranslator().translate(text).translated_query == {"type": "kv", "action": "count"}


def test_a_table_called_keys_comes_first():
    query = NLQueryTranslator().translate("count keys", {"tables": ["keys"]}).translated_query
    assert query == {"type": "sql", "action": "count", "table": "keys"}
