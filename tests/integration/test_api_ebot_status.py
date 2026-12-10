"""POST /ebot/query answers a failed query with an error status (eDB#349).

It answered 200 whenever the translated query failed to parse or to run, with
the failure only in the body's result. The body is unchanged; the status now
says what happened: 422 if the query parser refuses the query, 400 if the
store does, and an unexpected error is no longer swallowed.
"""

import pytest

import edb.api.routes.ebot as ebot_route
from edb.ebot.models import TranslationResult
from edb.query.planner import QueryPlanner


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def items(app_client):
    db = app_client.app.state.edb.database
    db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY)")
    db.sql.insert_many("items", [{"id": 1}, {"id": 2}])
    return "items"


def test_a_query_that_runs_is_still_200(app_client, h, items):
    resp = app_client.post("/ebot/query", json={"text": "show all items"}, headers=h)
    assert resp.status_code == 200
    assert resp.json()["result"]["success"] is True


def test_a_query_the_store_refuses_is_400(app_client, h):
    resp = app_client.post("/ebot/query", json={"text": "show all nosuchtable"}, headers=h)
    assert resp.status_code == 400
    body = resp.json()
    assert body["translated_query"]["table"] == "nosuchtable"
    assert body["result"]["success"] is False
    assert "nosuchtable" in body["result"]["error"]


def test_a_query_the_parser_refuses_is_422(app_client, h, items, monkeypatch):
    # The rule-based translator always emits well-formed queries; another
    # translator can emit one whose fields the query model refuses.
    def translate(self, text, context=None):
        return TranslationResult(
            original_text=text,
            translated_query={"type": "sql", "action": "select", "table": "items", "columns": "id"},
            confidence=0.5,
            explanation="SELECT with columns that are not a list",
        )

    monkeypatch.setattr(ebot_route.NLQueryTranslator, "translate", translate)
    resp = app_client.post("/ebot/query", json={"text": "show all items"}, headers=h)
    assert resp.status_code == 422
    body = resp.json()
    assert body["result"]["success"] is False
    assert "Invalid query fields" in body["result"]["error"]


def test_an_unexpected_error_is_not_swallowed(app_client, h, items, monkeypatch):
    def execute(self, query):
        raise RuntimeError("simulated: the planner broke")

    monkeypatch.setattr(QueryPlanner, "execute", execute)
    # The test client re-raises a server error; a real client gets a 500.
    with pytest.raises(RuntimeError, match="simulated"):
        app_client.post("/ebot/query", json={"text": "show all items"}, headers=h)


def test_a_bug_in_a_store_is_a_500_not_a_400(app_client, h, items, monkeypatch):
    # The planner returned it as success=False, so the route answered 400 with
    # the exception's text, as if the query were at fault (eDB#367).
    from fastapi.testclient import TestClient

    from edb.core.relational import RelationalStore

    def select(self, *args, **kwargs):
        raise TypeError("simulated: internal detail")

    monkeypatch.setattr(RelationalStore, "select", select)
    client = TestClient(app_client.app, raise_server_exceptions=False)
    resp = client.post("/ebot/query", json={"text": "show all items"}, headers=h)
    assert resp.status_code == 500
    assert "internal detail" not in resp.text
    # The failed query is in the audit log, as an executed one is.
    entries = app_client.app.state.edb.audit.get_logs(event_type="ebot")
    assert [e["action"] for e in entries][:1] == ["nl_query_failed"]


def test_a_translation_only_request_is_200(app_client, h):
    resp = app_client.post(
        "/ebot/query", json={"text": "show all nosuchtable", "execute": False}, headers=h
    )
    assert resp.status_code == 200
    assert "result" not in resp.json()


def test_the_published_schema_lists_each_status(app_client):
    responses = app_client.get("/openapi.json").json()["paths"]["/ebot/query"]["post"]["responses"]
    assert set(responses) >= {"200", "400", "422"}
    for code in ("200", "400"):
        schema = responses[code]["content"]["application/json"]["schema"]
        assert schema["type"] == "object"
    # A 422 is FastAPI's validation error or the eBot body; both are declared.
    shapes = responses["422"]["content"]["application/json"]["schema"]["anyOf"]
    assert {"$ref": "#/components/schemas/HTTPValidationError"} in shapes
    assert {"type": "object", "additionalProperties": True} in shapes
