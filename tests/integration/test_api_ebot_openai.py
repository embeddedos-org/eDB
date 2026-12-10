"""POST /ebot/query with EDB_EBOT_PROVIDER=openai asks the LLM, and its query
goes through the same checks as a rule-based one (eDB#382).

The OpenAI client is a stub: no network, no API key, no openai package needed.
"""

import sys
import types

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def llm(app_client, monkeypatch):
    """Switch the running app to the openai provider; set ``answer`` to the
    JSON the LLM replies with. ``calls`` records what each client was given."""
    config = app_client.app.state.edb.config
    monkeypatch.setattr(config, "ebot_provider", "openai")
    monkeypatch.setattr(config, "ebot_openai_api_key", "sk-test")
    monkeypatch.setattr(config, "ebot_openai_model", "gpt-4o-mini")
    stub = types.SimpleNamespace(answer="{}", calls=[])

    def client(**kwargs):
        def create(**request):
            stub.calls.append({**kwargs, **request})
            message = types.SimpleNamespace(content=stub.answer)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

        return types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
        )

    module = types.ModuleType("openai")
    module.__dict__["OpenAI"] = client
    monkeypatch.setitem(sys.modules, "openai", module)
    return stub


def test_the_llm_query_runs(app_client, h, llm):
    # Every request answered "Provider 'openai' not available. Use 'rule_based'."
    assert app_client.put("/kv/greeting", json={"value": "hello"}, headers=h).status_code == 200
    llm.answer = '{"type": "kv", "action": "get", "key": "greeting"}'
    resp = app_client.post("/ebot/query", json={"text": "what is the greeting"}, headers=h)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["translated_query"] == {"type": "kv", "action": "get", "key": "greeting"}
    assert body["result"]["data"] == "hello"
    assert llm.calls[0]["api_key"] == "sk-test"
    assert llm.calls[0]["model"] == "gpt-4o-mini"


def test_an_internal_table_from_the_llm_is_refused(app_client, h, llm):
    llm.answer = '{"type": "sql", "action": "select", "table": "_edb_users"}'
    resp = app_client.post("/ebot/query", json={"text": "show every account"}, headers=h)
    body = resp.json()
    assert body["success"] is False
    assert body["error"] == "Invalid or reserved name: '_edb_users'"
    assert "result" not in body


def test_raw_sql_from_the_llm_is_refused(app_client, h, llm):
    llm.answer = '{"type": "sql", "action": "raw", "raw_sql": "DROP TABLE users"}'
    body = app_client.post("/ebot/query", json={"text": "tidy up"}, headers=h).json()
    assert body["success"] is False
    assert body["error"] == "Raw SQL is not allowed via eBot; use POST /sql/execute"
    assert "result" not in body  # refused before the query engine ran


def test_an_action_that_is_not_a_string_is_refused(app_client, h, llm):
    # A list action made the permission lookup raise TypeError: a 500.
    llm.answer = '{"type": "kv", "action": ["get"], "key": "k"}'
    resp = app_client.post("/ebot/query", json={"text": "get k"}, headers=h)
    assert resp.status_code == 200
    assert resp.json()["error"] == "Invalid query action: ['get']"


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ("{}", "None"),
        ('{"type": "kv", "key": "k"}', "None"),
        ('{"type": "kv", "action": "", "key": "k"}', "''"),
    ],
)
def test_a_missing_or_empty_action_is_refused(app_client, h, llm, answer, shown):
    # It answered "Permission denied: role 'admin' cannot ''" (eDB#388 review).
    llm.answer = answer
    resp = app_client.post("/ebot/query", json={"text": "get k"}, headers=h)
    assert resp.status_code == 200
    assert resp.json()["error"] == f"Invalid query action: {shown}"


def test_json_that_is_not_an_object_is_refused(app_client, h, llm):
    llm.answer = '"select everything"'
    resp = app_client.post("/ebot/query", json={"text": "everything"}, headers=h)
    assert resp.status_code == 200
    assert resp.json() == {
        "success": False,
        "original_text": "everything",
        "error": "LLM did not return a JSON object (got str)",
    }
