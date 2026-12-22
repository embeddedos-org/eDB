"""The words "list tables" are a command only where a command can be."""

import pytest

from edb.ebot.translator import LIST_TABLES_SQL, NLQueryTranslator

LISTS = {
    "tables": {"type": "sql", "action": "raw", "raw_sql": LIST_TABLES_SQL},
    "collections": {"type": "document", "action": "list_collections", "collection": ""},
    "keys": {"type": "kv", "action": "list"},
}


def _query(text):
    return NLQueryTranslator().translate(text).translated_query


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize(
    "form", ["list {}", "show {}", "LIST {}", "show me all the {}", "get {}", "please list {}"]
)
def test_the_command(form, name):
    assert _query(form.format(name)) == LISTS[name]


def test_the_words_inside_a_value():
    inserted = _query("insert note='list tables' into notes")
    assert (inserted["action"], inserted["data"]) == ("insert", {"note": "list tables"})
    assert _query("find notes where title=list keys")["filter"] == {"title": "list keys"}
    assert _query("delete from notes where title=show tables")["action"] == "delete"


def test_other_names_are_still_tables():
    assert _query("show all users")["table"] == "users"
    assert _query("show tables_old")["table"] == "tables_old"
    assert _query("get key list keys") == {"type": "kv", "action": "get", "key": "list keys"}
