"""A field the query type does not have is refused, not ignored."""

import pytest

from edb.query.parser import QueryParseError, QueryParser


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"type": "sql", "action": "select", "table": "t", "filter": {"a": 1}}, "filter"),
        ({"type": "document", "action": "find", "collection": "c", "where": {"a": 1}}, "where"),
        ({"type": "kv", "action": "set", "key": "k", "value": 1, "expires": 5}, "expires"),
    ],
)
def test_the_field_is_named(query, field):
    with pytest.raises(QueryParseError, match=rf"Unknown field\(s\): {field}\. Valid: type, action"):
        QueryParser().parse(query)


def test_every_known_field_is_accepted():
    query = {"type": "sql", "action": "select", "table": "t", "where": {"a": 1}, "limit": 5}
    assert QueryParser().parse(query).sql.where == {"a": 1}
