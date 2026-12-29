# SPDX-License-Identifier: MIT
"""The eBot sanitizer warns about a NUL character instead of dropping it silently.

sanitize_string() removes NUL characters, so "get key a\\x00b" was translated
as "get key ab": another key than the one in the request, with no warning.
POST /ebot/query refuses a request with any warning.
"""

import pytest

from edb.ebot.sanitizer import PromptSanitizer


@pytest.mark.parametrize("text", ["get key a\x00b", "\x00show users", "show users\x00"])
def test_a_nul_character_is_warned(text: str) -> None:
    _, warnings = PromptSanitizer().sanitize_input(text)
    assert "NUL character in query" in warnings


def test_clean_text_has_no_warning() -> None:
    assert PromptSanitizer().sanitize_input("get key ab") == ("get key ab", [])
