# SPDX-License-Identifier: MIT
"""Unit tests for edb.core.json_limits.check_json_storable() (eDB#367).

check_json_storable() is the check for values stored as JSON text (documents
and key-value values): everything check_json_value() refuses, plus any value
json.dumps() cannot store. test_unit_api_validation.py covers only
check_json_value(), and the query-layer tests reach check_json_storable()
through QueryParser; these tests call it directly, so the contract the two
functions share and the one place they differ are pinned on their own.
"""

import json
from collections import OrderedDict
from decimal import Decimal
from typing import Any

import pytest

from edb.core.json_limits import MAX_JSON_DEPTH, check_json_storable, check_json_value


class _Thing:
    pass


# Values json.dumps() raises TypeError on, each nested below a shallow prefix so
# the walk has to reach it.
_NOT_JSON = [
    {1, 2},
    frozenset({"a"}),
    b"raw",
    bytearray(b"raw"),
    Decimal("1.5"),
    _Thing(),
    1 + 2j,
]


@pytest.mark.parametrize("bad", _NOT_JSON, ids=lambda v: type(v).__name__)
def test_refuses_a_value_json_dumps_cannot_store(bad):
    with pytest.raises(TypeError):
        json.dumps(bad)
    with pytest.raises(ValueError, match=f"{type(bad).__name__} is not a JSON type"):
        check_json_storable(bad)


@pytest.mark.parametrize("bad", _NOT_JSON, ids=lambda v: type(v).__name__)
def test_refuses_a_non_json_value_nested_in_lists_tuples_and_dicts(bad):
    value = {"a": [1, ({"b": [bad]},)]}
    with pytest.raises(ValueError, match="is not a JSON type"):
        check_json_storable(value)


@pytest.mark.parametrize("bad", _NOT_JSON, ids=lambda v: type(v).__name__)
def test_check_json_value_lets_the_same_values_through(bad):
    # The one difference between the two checks: SQL row data goes through
    # check_json_value(), where bytes are a valid BLOB, so it must not refuse
    # a value only because json.dumps() cannot store it.
    value = {"a": [bad]}
    assert check_json_value(value) is value


def test_accepts_every_json_type_and_returns_the_same_object():
    value = {
        "s": "x",
        "unicode": "café 日本 \U0001f600",
        "i": -(2**70),
        "f": -0.0,
        "t": True,
        "fa": False,
        "n": None,
        "l": [],
        "d": {},
        "tuple": (1, [2, (3,)]),
    }
    assert check_json_storable(value) is value
    json.dumps(value)  # and json.dumps() really can store it


def test_accepts_subclasses_of_json_types():
    # json.dumps() stores a dict, str or int subclass as its base type.
    class Name(str):
        pass

    class Count(int):
        pass

    value = OrderedDict([("name", Name("ada")), ("n", Count(3))])
    assert check_json_storable(value) is value
    assert json.loads(json.dumps(value)) == {"name": "ada", "n": 3}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_still_refuses_non_finite_numbers(bad):
    with pytest.raises(ValueError, match="not valid JSON numbers"):
        check_json_storable({"a": [bad]})


@pytest.mark.parametrize("value", [{1: "a"}, {"a": [{None: 1}]}, [{(1, 2): 3}]])
def test_still_refuses_a_dict_key_that_is_not_a_string(value):
    with pytest.raises(ValueError, match="keys must be strings"):
        check_json_storable(value)


def _wrapped(depth: int, leaf: Any) -> Any:
    value = leaf
    for _ in range(depth):
        value = [value]
    return value


def test_shares_the_depth_limit_of_check_json_value():
    at_limit = _wrapped(MAX_JSON_DEPTH, "x")
    assert check_json_storable(at_limit) is at_limit
    with pytest.raises(ValueError, match="levels deep"):
        check_json_storable(_wrapped(MAX_JSON_DEPTH + 1, "x"))


def test_a_non_json_leaf_past_the_depth_limit_is_refused_for_its_depth():
    # The depth check runs before the type check on each item, so a value both
    # too deep and not JSON is reported as too deep.
    with pytest.raises(ValueError, match="levels deep"):
        check_json_storable(_wrapped(MAX_JSON_DEPTH + 1, {1}))


def test_a_set_at_the_depth_limit_is_refused_for_its_type():
    with pytest.raises(ValueError, match="set is not a JSON type"):
        check_json_storable(_wrapped(MAX_JSON_DEPTH, {1}))


def test_a_set_is_not_walked_as_a_container():
    # A set is refused as a whole; it is not treated like a list whose items
    # happen to be valid, which json.dumps() would still fail on.
    with pytest.raises(ValueError, match="set is not a JSON type"):
        check_json_storable({"tags": {"a", "b"}})


def test_check_json_value_leaves_storable_values_alone_too():
    value = {"a": [1, "x", None, True, {"b": 2.5}]}
    assert check_json_value(value) is check_json_storable(value) is value
