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

    def test_json_that_is_not_an_object_is_an_error_result(self, monkeypatch):
        # It became "LLM error: 1 validation error for TranslationResult ...".
        _fake_openai(monkeypatch, "[1, 2]")
        r = NLQueryTranslator(provider="openai", api_key="sk-test").translate("show users")
        assert r.translated_query is None
        assert r.error == "LLM did not return a JSON object (got list)"

    def test_the_client_has_a_short_timeout_and_one_retry(self, monkeypatch):
        # The OpenAI client's own default waits up to 10 minutes, retrying twice.
        _fake_openai(monkeypatch)
        NLQueryTranslator(provider="openai", api_key="sk-test").translate("get the key k")
        assert _Client.made[-1].kwargs["timeout"] == 30.0
        assert _Client.made[-1].kwargs["max_retries"] == 1
        NLQueryTranslator(
            provider="openai", api_key="sk-test", timeout=5.0, max_retries=0
        ).translate("get the key k")
        assert (_Client.made[-1].kwargs["timeout"], _Client.made[-1].kwargs["max_retries"]) == (
            5.0,
            0,
        )

    def test_rule_based_does_not_build_an_llm(self):
        assert NLQueryTranslator()._llm is None

    def test_an_unknown_provider_is_still_an_error_result(self):
        r = NLQueryTranslator(provider="gpt-9").translate("show users")
        assert "not available" in r.error


class TestProviderSettings:
    @pytest.fixture(autouse=True)
    def _openai_installed(self, monkeypatch):
        # CI installs the dev extra, not ebot; the package check has its own test.
        monkeypatch.setattr("edb.config._openai_installed", lambda: True)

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

    def test_openai_with_a_blank_key_is_refused(self, monkeypatch):
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.setenv("EDB_EBOT_OPENAI_API_KEY", "   ")
        with pytest.raises(ValidationError, match="EDB_EBOT_OPENAI_API_KEY"):
            EDBConfig()

    def test_openai_with_an_empty_model_is_refused(self, monkeypatch):
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.setenv("EDB_EBOT_OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("EDB_EBOT_OPENAI_MODEL", " ")
        with pytest.raises(ValidationError, match="EDB_EBOT_OPENAI_MODEL"):
            EDBConfig()

    def test_openai_without_the_package_is_refused(self, monkeypatch):
        # Every request answered "OpenAI package not installed".
        monkeypatch.setattr("edb.config._openai_installed", lambda: False)
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.setenv("EDB_EBOT_OPENAI_API_KEY", "sk-test")
        with pytest.raises(ValidationError, match=r"pip install edb\[ebot\]"):
            EDBConfig()

    def test_rule_based_needs_no_package(self, monkeypatch):
        monkeypatch.setattr("edb.config._openai_installed", lambda: False)
        assert EDBConfig().ebot_provider == "rule_based"

    def test_openai_settings_are_not_checked_when_ebot_is_off(self, monkeypatch):
        # EDB_EBOT_ENABLED=false with a stale provider refused to start (#392 review).
        monkeypatch.setattr("edb.config._openai_installed", lambda: False)
        monkeypatch.delenv("EDB_EBOT_OPENAI_API_KEY", raising=False)
        config = EDBConfig(ebot_enabled=False, ebot_provider="openai", ebot_openai_model="")
        assert (config.ebot_enabled, config.ebot_provider) == (False, "openai")

    def test_openai_with_a_key_is_accepted(self, monkeypatch):
        monkeypatch.setenv("EDB_EBOT_PROVIDER", "openai")
        monkeypatch.setenv("EDB_EBOT_OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("EDB_EBOT_OPENAI_MODEL", "gpt-4o-mini")
        config = EDBConfig()
        assert (config.ebot_provider, config.ebot_openai_model) == ("openai", "gpt-4o-mini")


def test_the_package_check_finds_an_importable_module(monkeypatch):
    from edb import config as config_module

    monkeypatch.setattr(config_module.importlib.util, "find_spec", lambda name: None)
    assert config_module._openai_installed() is False
    monkeypatch.setattr(config_module.importlib.util, "find_spec", lambda name: object())
    assert config_module._openai_installed() is True
