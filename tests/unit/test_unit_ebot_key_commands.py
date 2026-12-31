"""eBot deletes a key and says whether one exists."""

import pytest

from edb.ebot.sanitizer import PromptSanitizer
from edb.ebot.translator import NLQueryTranslator


@pytest.mark.parametrize(
    ("text", "action", "key"),
    [
        ("delete key user:1", "delete", "user:1"),
        ("Remove key 'a b'", "delete", "a b"),
        ("does key user:1 exist", "exists", "user:1"),
        ("does key user:1 exist?", "exists", "user:1"),
        ("exists key A/b", "exists", "A/b"),
        ("delete key exist", "delete", "exist"),
    ],
)
def test_the_key_is_read(text, action, key):
    query = NLQueryTranslator().translate(text).translated_query
    assert query == {"type": "kv", "action": action, "key": key}


def test_a_table_called_key_can_still_be_deleted_from():
    query = NLQueryTranslator().translate("delete from key where id=1").translated_query
    assert (query["type"], query["table"]) == ("sql", "key")


def test_deleting_needs_the_permission():
    result = NLQueryTranslator().translate("delete key a")
    sanitizer = PromptSanitizer()
    assert "Permission denied" in sanitizer.validate_translation(result, "read_only").error
    assert sanitizer.validate_translation(result, "read_write").error is None


def test_a_long_run_of_spaces_stays_linear():
    NLQueryTranslator().translate("delete key" + " " * 100_000 + "\n!")
