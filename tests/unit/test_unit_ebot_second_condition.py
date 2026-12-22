"""A second condition is refused, not read as part of the first one's value."""

import time

import pytest

from edb.ebot.translator import NLQueryTranslator

HEADS = ["find users where ", "delete from users where "]


def _value(text):
    query = NLQueryTranslator().translate(text).translated_query
    return next(iter((query.get("filter") or query.get("where")).values()))


@pytest.mark.parametrize("head", HEADS)
@pytest.mark.parametrize(
    "conditions",
    ["a=1 and b=2", "a=1 OR a=2", "a='1' and b='2'", "a=x and age > 3", 'a="x"  and  b != 2'],
)
def test_refused(head, conditions):
    result = NLQueryTranslator().translate(head + conditions)
    assert result.translated_query is None
    assert result.error.startswith("Only one condition is supported")


@pytest.mark.parametrize("head", HEADS)
@pytest.mark.parametrize(
    ("condition", "value"),
    [
        ("genre=rock and roll", "rock and roll"),
        ("a='x and b=2'", "x and b=2"),
        ("a=band b", "band b"),
        ("note=sand=x", "sand=x"),
    ],
)
def test_one_condition_is_read_as_before(head, condition, value):
    assert _value(head + condition) == value


def test_a_long_query_is_checked_in_linear_time():
    text = "find u where a=" + " and " * 4000 + " " * 20000 + "x" * 20000
    start = time.perf_counter()
    NLQueryTranslator().translate(text)
    assert time.perf_counter() - start < 2
