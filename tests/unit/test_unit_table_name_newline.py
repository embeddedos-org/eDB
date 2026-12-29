"""A name with a trailing newline is not a valid table or column name."""

import pytest

from edb.security.input_validation import InputValidator


@pytest.mark.parametrize("name", ["users\n", "users\n\n", "\nusers", "a" * 65])
def test_refused(name):
    assert InputValidator().validate_table_name(name) is False
    assert InputValidator().validate_column_name(name) is False


@pytest.mark.parametrize("name", ["users", "_x1", "a" * 64])
def test_accepted(name):
    assert InputValidator().validate_table_name(name) is True
