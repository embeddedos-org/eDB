# SPDX-License-Identifier: MIT
"""LLMTranslator reads a fenced reply whose JSON is on the fence's line.

The fence was removed by dropping everything up to the first newline, so a
reply like ```json {"type": ...}``` lost its JSON with the fence and was
reported as invalid JSON. The OpenAI client is a stub: no network.
"""

import sys
import types

import pytest

from edb.ebot.llm_translator import LLMTranslator


def _reply(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    def create(**_kwargs: object) -> object:
        message = types.SimpleNamespace(content=content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    module = types.ModuleType("openai")
    module.__dict__["OpenAI"] = lambda **_kwargs: client
    monkeypatch.setitem(sys.modules, "openai", module)


@pytest.mark.parametrize(
    "content",
    [
        '```json {"type": "kv", "action": "list"}```',
        '```{"type": "kv", "action": "list"}```',
        '```{\n"type": "kv", "action": "list"}\n```',
        '```JSON\n{"type": "kv", "action": "list"}\n```',
        '```json\n{"type": "kv", "action": "list"}\n```',
        '{"type": "kv", "action": "list"}',
    ],
)
def test_the_json_is_read(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    _reply(monkeypatch, content)
    r = LLMTranslator(api_key="test").translate("list keys")
    assert r.error is None, r.error
    assert r.translated_query == {"type": "kv", "action": "list"}


def test_a_fence_around_text_that_is_not_json_is_still_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reply(monkeypatch, "```json\nnot json\n```")
    r = LLMTranslator(api_key="test").translate("list keys")
    assert r.translated_query is None
    assert r.error is not None and "invalid JSON" in r.error
