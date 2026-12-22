"""A query that is not an object is a parse error."""

import pytest

from edb.query.parser import QueryParseError, QueryParser


@pytest.mark.parametrize("query", [None, [1], "select", 5])
def test_refused(query):
    with pytest.raises(QueryParseError, match="must be an object"):
        QueryParser().parse(query)
