# SPDX-License-Identifier: MIT
"""check_sql_injection() flags a /* ... */ comment that spans lines.

SQL block comments may contain newlines, but ``.`` in the pattern did not
match one, so only a comment on a single line was flagged.
"""

import pytest

from edb.security.input_validation import InputValidator


@pytest.mark.parametrize("text", ["1/*\n x */", "admin'/*\r\n*/OR 1=1", "1/* x */"])
def test_flagged(text: str) -> None:
    assert InputValidator().check_sql_injection(text) is True


@pytest.mark.parametrize("text", ["a / b * c", "1/*\nno end"])
def test_clean(text: str) -> None:
    assert InputValidator().check_sql_injection(text) is False
