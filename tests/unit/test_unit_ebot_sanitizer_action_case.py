# SPDX-License-Identifier: MIT
"""The eBot sanitizer checks an action as QueryParser reads it, lower-cased.

The parser lower-cases a translated query's action, so "SELECT" runs as
"select", but the sanitizer looked "SELECT" up as it was written, found no
permission for it and refused it, even for an admin.
"""

import pytest

from edb.ebot.models import TranslationResult
from edb.ebot.sanitizer import PromptSanitizer
from edb.query.parser import QueryParser


def _check(query: dict, role: str) -> TranslationResult:
    result = TranslationResult(original_text="q", translated_query=query)
    return PromptSanitizer().validate_translation(result, user_role=role)


@pytest.mark.parametrize(
    "query",
    [
        {"type": "sql", "action": "SELECT", "table": "users"},
        {"type": "document", "action": "Find", "collection": "logs"},
        {"type": "kv", "action": "List"},
    ],
)
def test_an_upper_case_read_action_is_allowed(query: dict) -> None:
    r = _check(query, "admin")
    assert r.error is None, r.error
    QueryParser().parse(r.translated_query)  # and the parser accepts it


def test_an_upper_case_write_is_still_denied_to_read_only() -> None:
    r = _check({"type": "sql", "action": "INSERT", "table": "users", "data": {"a": 1}}, "read_only")
    assert r.error is not None and "Permission denied" in r.error


def test_upper_case_raw_is_refused_as_raw() -> None:
    r = _check({"type": "sql", "action": "RAW", "raw_sql": "DELETE FROM users"}, "admin")
    assert r.error == "Raw SQL is not allowed via eBot; use POST /sql/execute"
