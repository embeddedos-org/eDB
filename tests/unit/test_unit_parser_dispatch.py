"""QueryParser.parse() dispatches each QueryType to its own parser (#373).

_resolve_type() only returns the three QueryType members today. A fourth one
added later without a parser must fail loudly, not be read as another type:
before the dispatch table, parse() ended in `return self._parse_kv(...)`, so it
would have been parsed as a KV query (srpatcha, review of #373).
"""

import pytest

from edb.query.parser import QueryParser


def test_a_query_type_without_a_parser_is_not_parsed_as_another_type(monkeypatch):
    parser = QueryParser()
    monkeypatch.setattr(parser, "_resolve_type", lambda query_dict: "graph")
    with pytest.raises(KeyError):
        parser.parse({"type": "graph", "action": "get", "key": "k"})


@pytest.mark.parametrize(
    "query, expected",
    [
        ({"type": "sql", "action": "select", "table": "t"}, "sql"),
        ({"type": "document", "action": "find", "collection": "c"}, "document"),
        ({"type": "kv", "action": "get", "key": "k"}, "kv"),
    ],
)
def test_each_query_type_still_reaches_its_parser(query, expected):
    assert QueryParser().parse(query).type.value == expected
