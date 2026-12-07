# SPDX-License-Identifier: MIT
"""Unit tests for edb.core.json_limits, the validator shared by the API and query layers.

Pure-logic module: walks a decoded JSON value, rejects NaN/Infinity at any
depth so writes return 422 instead of storing invalid JSON that reads back as
null (#219, #223), and rejects values nested past MAX_JSON_DEPTH (#220).
"""
import json
import math
from typing import Any

import pytest

from edb.core.json_limits import MAX_JSON_DEPTH, check_json_value


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_rejects_non_finite_scalar(bad):
    with pytest.raises(ValueError, match="not valid JSON numbers"):
        check_json_value(bad)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_rejects_non_finite_nested_in_dict_and_list(bad):
    value = json.loads('{"a": [{"b": [' + bad + "]}]}")
    with pytest.raises(ValueError, match="not valid JSON numbers"):
        check_json_value(value)


def test_accepts_finite_values_and_returns_them_unchanged():
    value = {"a": [1, 2.5, "x", None, True, {"b": -0.0}]}
    assert check_json_value(value) is value


def test_accepts_special_but_finite_floats():
    for ok in (0.0, -0.0, 1e308, -1e308, 5e-324):
        assert math.isfinite(ok)
        assert check_json_value(ok) == ok


# Depth counts enclosing containers and the root is 0, so a value wrapped in
# MAX_JSON_DEPTH lists is the deepest accepted shape.


@pytest.mark.parametrize("open_, close", [("[", "]"), ('{"a":', "}")])
def test_accepts_a_value_at_exactly_the_depth_limit(open_, close):
    value = json.loads(open_ * MAX_JSON_DEPTH + "1.5" + close * MAX_JSON_DEPTH)
    assert check_json_value(value) is value


@pytest.mark.parametrize("open_, close", [("[", "]"), ('{"a":', "}")])
def test_rejects_a_value_one_level_past_the_limit(open_, close):
    depth = MAX_JSON_DEPTH + 1
    value = json.loads(open_ * depth + "1.5" + close * depth)
    with pytest.raises(ValueError, match="levels deep"):
        check_json_value(value)


def test_depth_rejection_does_not_recurse():
    # The walk has to stay iterative: it must reject deep input rather than
    # raise RecursionError out of request-model validation, which would reach
    # the client as a 500. Built in Python rather than parsed from text,
    # because how deep json.loads itself goes before raising RecursionError
    # varies by interpreter build and stack size; this test is about the
    # validator, not the parser.
    value: Any = 1.5
    for _ in range(20000):
        value = [value]
    with pytest.raises(ValueError, match="levels deep"):
        check_json_value(value)


def test_a_wide_shallow_value_is_not_treated_as_deep():
    # Depth is per branch, not a count of visited nodes.
    value = {str(i): [i, {"k": i}] for i in range(5000)}
    assert check_json_value(value) is value


def test_non_finite_is_still_found_below_a_shallow_prefix():
    value = json.loads("[" * 50 + "NaN" + "]" * 50)
    with pytest.raises(ValueError, match="not valid JSON numbers"):
        check_json_value(value)


def test_tuples_are_checked_like_lists():
    # json.dumps() writes a tuple as an array, so a Python caller's tuple must
    # not slip a NaN or an over-deep value past the check (eDB#274 review).
    with pytest.raises(ValueError, match="not valid JSON numbers"):
        check_json_value({"a": (1.0, float("nan"))})
    value: Any = 1
    for _ in range(MAX_JSON_DEPTH + 1):
        value = (value,)
    with pytest.raises(ValueError, match="levels deep"):
        check_json_value(value)


# A dict key that is not a string would be turned into one by json.dumps(), so
# {1: .., "1": ..} would collide in the stored object (eDB#318).
@pytest.mark.parametrize("value", [{1: "a"}, {"a": [{None: 1}]}, ({2.5: 1},), [{(1, 2): 3}]])
def test_rejects_a_dict_key_that_is_not_a_string(value):
    with pytest.raises(ValueError, match="keys must be strings"):
        check_json_value(value)


def test_accepts_string_keys_at_any_depth():
    value = {"a": {"b": [{"c": 1}]}}
    assert check_json_value(value) is value


# ── PageLimit / PageOffset refuse non-whole-number text (eDB#302) ─────────


def test_page_types_refuse_text_that_is_not_a_whole_number():
    from pydantic import TypeAdapter, ValidationError

    from edb.api.validation import PageLimit, PageOffset

    for page_type in (PageLimit, PageOffset):
        adapter = TypeAdapter(page_type)
        assert adapter.validate_python("5") == 5
        assert adapter.validate_python(5) == 5  # model fields and defaults
        for text in ("1.0", "1e2", "5."):
            with pytest.raises(ValidationError, match="must be a whole number"):
                adapter.validate_python(text)


class TestBodyPagingKeepsTheIntegerError:
    """A JSON body takes a JSON integer only; text gets the standard error (eDB#302)."""

    @pytest.mark.parametrize("value", ["2", "2.0", "five"])
    def test_a_string_limit_or_offset_in_a_body_gets_int_type(self, value):
        from pydantic import ValidationError

        from edb.api.routes.documents import DocumentFilterRequest
        from edb.api.routes.sql import SelectRequest

        for model in (DocumentFilterRequest, SelectRequest):
            for field in ("limit", "offset"):
                with pytest.raises(ValidationError) as exc:
                    model.model_validate_json(json.dumps({field: value}))
                assert [e["type"] for e in exc.value.errors()] == ["int_type"]
