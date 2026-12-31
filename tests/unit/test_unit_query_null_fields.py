"""A null optional field is a field left out."""

import pytest

from edb.query.parser import QueryParseError, QueryParser

parse = QueryParser().parse


def test_null_is_left_out():
    raw = {"type": "sql", "action": "raw", "raw_sql": "SELECT 1"}
    assert parse({**raw, "table": None}) == parse(raw)
    listing = {"type": "document", "action": "list_collections"}
    assert parse({**listing, "collection": None}) == parse(listing)
    update = {"type": "document", "action": "update", "collection": "c", "doc_id": "1", "data": {}}
    assert parse({**update, "merge": None}) == parse(update)
    assert parse({**update, "merge": False}).document.merge is False


@pytest.mark.parametrize(
    "query",
    [
        {"type": "sql", "action": "select", "table": None},
        {"type": "document", "action": "find", "collection": None},
        {"type": "sql", "action": "raw", "raw_sql": "SELECT 1", "table": 5},
    ],
)
def test_a_required_or_wrong_field_is_still_refused(query):
    with pytest.raises(QueryParseError):
        parse(query)
