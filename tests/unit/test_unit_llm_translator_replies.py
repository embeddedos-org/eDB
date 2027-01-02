"""How LLMTranslator builds its request and reads the LLM's reply.

The OpenAI client is a stub installed as the ``openai`` module: no network, no
API key and no openai package are needed. The existing tests cover a fenced
``json`` reply, invalid JSON, a list reply, a failing client constructor and the
context suffix; these cover the rest of the request and the other reply shapes.
"""

import sys
import types
from typing import Any

import pytest

from edb.ebot.llm_translator import SYSTEM_PROMPT, LLMTranslator


class _Recorder:
    """What the stub client was built with and asked."""

    def __init__(self) -> None:
        self.client_kwargs: dict[str, Any] = {}
        self.request: dict[str, Any] = {}


def _install(monkeypatch, content: Any = '{"type": "kv", "action": "list"}', error=None):
    """Install a stub ``openai`` module whose completion answers *content*.

    If *error* is given, the completion call raises it instead.
    """
    seen = _Recorder()

    def create(**kwargs):
        seen.request = kwargs
        if error is not None:
            raise error
        message = types.SimpleNamespace(content=content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    def client(**kwargs):
        seen.client_kwargs = kwargs
        return types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
        )

    module = types.ModuleType("openai")
    module.__dict__["OpenAI"] = client
    monkeypatch.setitem(sys.modules, "openai", module)
    return seen


def test_base_url_is_left_out_when_none_is_set(monkeypatch):
    # Left out, the client uses its own default endpoint.
    seen = _install(monkeypatch)
    LLMTranslator(api_key="sk-test").translate("list keys")
    assert "base_url" not in seen.client_kwargs
    assert seen.client_kwargs["api_key"] == "sk-test"


def test_the_request_has_a_low_temperature_and_a_token_cap(monkeypatch):
    seen = _install(monkeypatch)
    LLMTranslator(api_key="sk-test").translate("list keys")
    assert seen.request["temperature"] == 0.1
    assert seen.request["max_tokens"] == 500
    assert seen.request["model"] == "gpt-3.5-turbo"


def test_the_system_prompt_comes_first_and_the_text_alone_without_context(monkeypatch):
    seen = _install(monkeypatch)
    LLMTranslator(api_key="sk-test").translate("list keys")
    assert seen.request["messages"] == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "list keys"},
    ]


def test_an_empty_context_adds_nothing_to_the_message(monkeypatch):
    seen = _install(monkeypatch)
    LLMTranslator(api_key="sk-test").translate("list keys", context={})
    assert seen.request["messages"][1]["content"] == "list keys"


def test_a_successful_reply_carries_the_model_and_a_confidence(monkeypatch):
    _install(monkeypatch)
    r = LLMTranslator(api_key="sk-test", model="gpt-4o-mini").translate("list keys")
    assert r.error is None
    assert r.original_text == "list keys"
    assert r.confidence == 0.8
    assert r.explanation == "LLM-generated query (gpt-4o-mini)"


@pytest.mark.parametrize(
    "content",
    [
        '  \n{"type": "kv", "action": "list"}\n\t ',
        '```\n{"type": "kv", "action": "list"}\n```',
        '```json\n{"type": "kv", "action": "list"}\n```\n',
        '\n  ```json\n{"type": "kv", "action": "list"}\n```',
    ],
    ids=[
        "surrounding-whitespace",
        "fence-without-language",
        "fence-with-trailing-newline",
        "whitespace-before-fence",
    ],
)
def test_whitespace_and_code_fences_around_the_json_are_removed(monkeypatch, content):
    _install(monkeypatch, content)
    r = LLMTranslator(api_key="sk-test").translate("list keys")
    assert r.error is None
    assert r.translated_query == {"type": "kv", "action": "list"}


def test_non_ascii_text_in_the_reply_is_kept(monkeypatch):
    _install(monkeypatch, '{"type": "kv", "action": "get", "key": "café-ключ"}')
    r = LLMTranslator(api_key="sk-test").translate("get the key café-ключ")
    assert r.translated_query == {"type": "kv", "action": "get", "key": "café-ключ"}


@pytest.mark.parametrize("content", [None, "", "   "], ids=["none", "empty", "blank"])
def test_an_empty_reply_is_an_invalid_json_error(monkeypatch, content):
    _install(monkeypatch, content)
    r = LLMTranslator(api_key="sk-test").translate("list keys")
    assert r.translated_query is None
    assert r.error.startswith("LLM returned invalid JSON: ")


@pytest.mark.parametrize(
    "content, kind",
    [('"select"', "str"), ("42", "int"), ("null", "NoneType"), ("true", "bool")],
)
def test_json_that_is_not_an_object_names_what_it_was(monkeypatch, content, kind):
    _install(monkeypatch, content)
    r = LLMTranslator(api_key="sk-test").translate("list keys")
    assert r.translated_query is None
    assert r.error == f"LLM did not return a JSON object (got {kind})"


def test_a_failing_completion_call_is_an_error_result_with_its_message(monkeypatch):
    seen = _install(monkeypatch, error=TimeoutError("read timed out"))
    r = LLMTranslator(api_key="sk-test").translate("list keys")
    assert seen.request["model"] == "gpt-3.5-turbo"  # the call was made
    assert r.translated_query is None
    assert r.error == "LLM error: read timed out"
