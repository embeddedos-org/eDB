"""Unit tests for src/edb/core/paging.py (eDB#285).

One definition of SQLite's integer bound and of the limit/offset check, shared
by the key-value, relational and graph stores and the audit log.
"""

import pytest

import edb.core.graph
import edb.core.keyvalue
import edb.core.relational
import edb.security.audit
from edb.core.paging import MAX_PAGE_OFFSET, MAX_SQLITE_INT, check_page_arg
from edb.security.audit import MAX_ENTRY_ID


def test_the_bound_is_sqlites_largest_integer():
    assert MAX_SQLITE_INT == 2**63 - 1
    assert MAX_PAGE_OFFSET == MAX_SQLITE_INT
    assert MAX_ENTRY_ID == MAX_SQLITE_INT


@pytest.mark.parametrize(
    "value, minimum", [(0, 0), (1, 1), (MAX_SQLITE_INT, 0), (MAX_SQLITE_INT, 1)]
)
def test_an_int_in_range_passes(value, minimum):
    check_page_arg("limit", value, minimum)


def test_the_minimum_defaults_to_zero():
    check_page_arg("offset", 0)
    with pytest.raises(ValueError, match="offset must be between 0 and"):
        check_page_arg("offset", -1)


@pytest.mark.parametrize("value, minimum", [(0, 1), (-1, 0), (MAX_SQLITE_INT + 1, 0)])
def test_an_int_out_of_range_is_refused_with_the_bounds(value, minimum):
    with pytest.raises(ValueError) as excinfo:
        check_page_arg("limit", value, minimum)
    assert str(excinfo.value) == (
        f"limit must be between {minimum} and {MAX_SQLITE_INT}, not {value}"
    )


@pytest.mark.parametrize(
    "value, type_name",
    [(True, "bool"), (False, "bool"), (2.0, "float"), ("5", "str"), (None, "NoneType")],
)
def test_a_value_that_is_not_an_int_is_refused(value, type_name):
    with pytest.raises(TypeError) as excinfo:
        check_page_arg("offset", value)
    assert str(excinfo.value) == f"offset must be an int, not {type_name}"


@pytest.mark.parametrize(
    "module", [edb.core.keyvalue, edb.core.graph, edb.core.relational, edb.security.audit]
)
def test_every_store_uses_the_shared_check(module):
    # A copy that drifted could refuse a value the routes accept (eDB#285).
    assert module.check_page_arg is check_page_arg
    assert not hasattr(module, "_check_page_arg")
    assert not hasattr(module, "_MAX_SQLITE_INT")
