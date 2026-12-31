"""An insert whose column name cannot be read whole is refused."""

import pytest

from edb.ebot.translator import NLQueryTranslator


@pytest.mark.parametrize("pair", ["first-name=Ada", "user.name=Ada", "a=1, $name = Ada"])
def test_refused(pair):
    result = NLQueryTranslator().translate(f"insert {pair} into users")
    assert result.translated_query is None
    assert "column name ending in 'name'" in result.error


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("first_name=Ada", {"first_name": "Ada"}),
        ("a=1,b=2, c = 3", {"a": "1", "b": "2", "c": "3"}),
        ("a new user name=Ada", {"name": "Ada"}),
        ("note='first-name=Ada'", {"note": "first-name=Ada"}),
        ("url=x-y=z", {"url": "x-y=z"}),
        ("(name=Ada, age=3", {"name": "Ada", "age": "3"}),
    ],
)
def test_other_inserts_are_unchanged(data, expected):
    query = NLQueryTranslator().translate(f"insert {data} into users").translated_query
    assert query["data"] == expected
