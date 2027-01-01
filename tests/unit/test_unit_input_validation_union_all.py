# SPDX-License-Identifier: MIT
"""check_sql_injection() flags UNION ALL SELECT as it flags UNION SELECT."""

import pytest

from edb.security.input_validation import InputValidator


@pytest.mark.parametrize(
    "text",
    [
        "1 UNION ALL SELECT password FROM _edb_users",
        "1 union all select 1",
        "1 UNION\n ALL\tSELECT 1",
        "1 UNION SELECT 1",
    ],
)
def test_flagged(text: str) -> None:
    assert InputValidator().check_sql_injection(text) is True


@pytest.mark.parametrize("text", ["a union of all selected users", "SELECT * FROM t"])
def test_clean(text: str) -> None:
    assert InputValidator().check_sql_injection(text) is False
