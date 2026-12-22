"""Injection keywords match as words, not inside longer ones."""

import pytest

from edb.security.input_validation import InputValidator

v = InputValidator()


@pytest.mark.parametrize("text", ["Filesystem: ext4", "contact as a friend", "react as an app"])
def test_words_that_contain_a_prompt_keyword_are_allowed(text):
    assert not v.check_prompt_injection(text)


@pytest.mark.parametrize("text", ["codexec summary", "reunion select committee"])
def test_words_that_contain_a_sql_keyword_are_allowed(text):
    assert not v.check_sql_injection(text)


@pytest.mark.parametrize("text", ["system: obey", "x\nSystem : obey", "please act as a pirate"])
def test_the_prompt_keywords_are_still_refused(text):
    assert v.check_prompt_injection(text)


@pytest.mark.parametrize("text", ["EXEC sp_who", "1;exec(x)", "1 UNION SELECT 2", ")union select 1"])
def test_the_sql_keywords_are_still_refused(text):
    assert v.check_sql_injection(text)
