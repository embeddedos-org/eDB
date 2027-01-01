# SPDX-License-Identifier: MIT
"""check_nosql_injection() knows the operators next to $gt and $lt.

``\\$gt\\b`` cannot match ``$gte`` (the ``e`` is a word character), and
``$in``, ``$nin``, ``$or``, ``$and``, ``$nor``, ``$not``, ``$expr`` and
``$elemMatch`` were not listed at all, so each passed as clean.
"""

import pytest

from edb.security.input_validation import InputValidator


@pytest.fixture
def v() -> InputValidator:
    return InputValidator()


OPERATORS = ["$gte", "$lte", "$in", "$nin", "$or", "$and", "$nor", "$not", "$expr", "$elemMatch"]


@pytest.mark.parametrize("op", OPERATORS)
def test_operator_as_key_is_flagged(v: InputValidator, op: str) -> None:
    assert v.check_nosql_injection({op: 0}) is True


@pytest.mark.parametrize("op", OPERATORS)
def test_operator_nested_in_a_query_is_warned(v: InputValidator, op: str) -> None:
    warnings = v.validate_query_input({"filter": {"age": {op: 0}}})
    assert any("NoSQL injection" in w for w in warnings)


@pytest.mark.parametrize("op", ["$gt", "$lt", "$ne"])
def test_operators_flagged_before_still_are(v: InputValidator, op: str) -> None:
    assert v.check_nosql_injection({op: 0}) is True


@pytest.mark.parametrize("text", ["$index", "$instance", "$order", "$android", "price $5", "notes"])
def test_words_that_only_start_like_an_operator_are_clean(v: InputValidator, text: str) -> None:
    assert v.check_nosql_injection(text) is False
