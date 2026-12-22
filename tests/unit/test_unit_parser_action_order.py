"""An invalid action's error lists the valid ones in a fixed order."""

import pytest

from edb.query.parser import QueryParseError, QueryParser


@pytest.mark.parametrize(
    ("query_type", "actions"),
    [
        ("sql", QueryParser.VALID_SQL_ACTIONS),
        ("document", QueryParser.VALID_DOC_ACTIONS),
        ("kv", QueryParser.VALID_KV_ACTIONS),
    ],
)
def test_actions_are_sorted(query_type, actions):
    with pytest.raises(QueryParseError) as error:
        QueryParser().parse({"type": query_type, "action": "nope"})
    assert str(error.value).endswith(f"Valid: {', '.join(sorted(actions))}")
