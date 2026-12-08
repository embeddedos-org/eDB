"""EDB_EBOT_PROVIDER=openai hands eBot's translation to LLMTranslator, and a
provider eBot cannot use is refused at startup (eDB#382).

The OpenAI client is a stub: no network, no API key, no openai package needed.
"""

import sys
import types
from typing import ClassVar

import pytest
from pydantic import ValidationError

from edb.config import EDBConfig
from edb.ebot.translator import NLQueryTranslator


class _Client:
    """Stands in for openai.OpenAI: records its arguments, answers ``content``."""

    made: ClassVar[list["_Client"]] = []

    def __init__(self, content: str, **kwargs):
        self.kwargs = kwargs
        self.request: dict = {}
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))
        _Client.made.append(self)
        self._content = content

    def _create(self, **kwargs):
        self.request = kwargs
        message = types.SimpleNamespace(content=self._content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


def _fake_openai(monkeypatch, content='{"type": "kv", "action": "get", "key": "k"}'):
    module = types.ModuleType("openai")
    module.__dict__["OpenAI"] = lambda **kwargs: _Client(content, **kwargs)
    monkeypatch.setitem(sys.modules, "openai", module)


class TestOpenAIProvider:
    def test_the_llm_translates(self, monkeypatch):
        # It answered "Provider 'openai' not available. Use 'rule_based'."
        _fake_openai(monkeypatch)
        t = NLQueryTranslator(provider="openai", api_key="sk-test", model="gpt-4o-mini")
        r = t.translate("get the key k", {"tables": ["users"]})
        assert r.error is None
        assert r.translated_query == {"type": "kv", "action": "get", "key": "k"}
        assert _Client.made[-1].kwargs["api_key"] == "sk-test"
        assert _Client.made[-1].request["model"] == "gpt-4o-mini"
        assert '"tables": ["users"]' in _Client.made[-1].request["messages"][1]["content"]

    def test_the_text_is_stripped_and_empty_text_refused_first(self, monkeypatch):
        _fake_openai(monkeypatch)
        t = NLQueryTranslator(provider="openai", api_key="sk-test")
        before = len(_Client.made)
        assert t.translate("   ").error == "Empty query"
        assert len(_Client.made) == before  # the LLM was not asked
        t.translate("  get the key k  ")
        assert _Client.made[-1].request["messages"][1]["content"] == "get the key k"

    def test_an_llm_failure_is_an_error_result(self, monkeypatch):
        _fake_openai(monkeypatch, "not json")
        r = NLQueryTranslator(provider="openai", api_key="sk-test").translate("show users")
        assert r.translated_query is None
        assert "invalid JSON" in r.error

    def test_rule_based_does_not_build_an_llm(self):
        assert NLQueryTranslator()._llm is None

    def test_an_unknown_provider_is_still_an_error_result(self):
        r = NLQueryTranslator(provider="gpt-9").translate("show users")
        assert "not available" in r.error


class TestProviderSettings:
    def test_rule_based_is_the_default(self):
        assert EDBConfig().ebot_provider == "rule_based"

    def test_an_unknown_provider_is_refused(self, monkeypatch):
        # It was accepted, and every eBot request then failed.
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "opnai")
        with pytest.raises(ValidationError, match="EDB_EBOT_PROVIDER"):
            EDBConfig()

    def test_openai_without_a_key_is_refused(self, monkeypatch):
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.delenv("EDB_EBOT_OPENAI_API_KEY", raising=False)
        with pytest.raises(ValidationError, match="EDB_EBOT_OPENAI_API_KEY"):
            EDBConfig()

    def test_openai_with_a_key_is_accepted(self, monkeypatch):
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.setenv("EDB_EBOT_OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("EDB_EBOT_OPENAI_MODEL", "gpt-4o-mini")
        config = EDBConfig()
        assert (config.ebot_provider, config.ebot_openai_model) == ("openai", "gpt-4o-mini")
