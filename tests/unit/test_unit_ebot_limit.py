"""eBot reads a limit at the end of a select."""

import pytest

from edb.ebot.translator import NLQueryTranslator


def translate(text):
    return NLQueryTranslator().translate(text)


@pytest.mark.parametrize(
    ("text", "limit"),
    [("show users limit 5", 5), ("List all users LIMIT 1000;", 1000), ("show users limit 007", 7)],
)
def test_the_limit_is_used(text, limit):
    query = translate(text).translated_query
    assert query == {"type": "sql", "action": "select", "table": "users", "limit": limit}


@pytest.mark.parametrize("limit", ["0", "1001", "9" * 5000])
def test_a_limit_out_of_range_is_an_error(limit):
    result = translate(f"show users limit {limit}")
    assert (result.error, result.translated_query) == ("The limit must be 1 to 1000", None)


@pytest.mark.parametrize("text", ["show limit", "show users", "show users limits 5"])
def test_other_text_has_no_limit(text):
    assert "limit" not in translate(text).translated_query


def test_a_long_run_of_spaces_stays_linear():
    translate("show users" + " limit" * 20_000 + " " * 50_000 + "x")
