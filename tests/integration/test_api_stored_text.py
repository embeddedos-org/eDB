"""Stored text that is not UTF-8 is answered with a 500 (eDB#406).

POST /ebot/query and the /sql routes answered 400, as if the request were at
fault, with the stored text in the body.
"""

import pytest
from fastapi.testclient import TestClient

DAMAGED = "CAST(X'7B22736563726574223A22636172642034313131FF227D' AS TEXT)"


def test_damaged_text_is_a_500_without_the_stored_text(app_client, admin_token):
    db = app_client.app.state.edb.database
    db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    db.sql.insert("items", {"id": 1, "name": "card 4111"})
    db.engine.execute(f"UPDATE items SET name = {DAMAGED}")
    client = TestClient(app_client.app, raise_server_exceptions=False)
    resp = client.post(
        "/ebot/query",
        json={"text": "show all items"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 500
    assert "4111" not in resp.text
    entries = app_client.app.state.edb.audit.get_logs(event_type="ebot")
    assert [e["action"] for e in entries][:1] == ["nl_query_failed"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/sql/tables/items", None),
        ("POST", "/sql/tables/items/select", {}),
        ("POST", "/sql/execute", {"sql": "SELECT * FROM items"}),
    ],
)
def test_the_sql_routes_answer_damaged_text_with_a_500(app_client, admin_token, method, path, body):
    db = app_client.app.state.edb.database
    db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    db.sql.insert("items", {"id": 1, "name": "card 4111"})
    db.engine.execute(f"UPDATE items SET name = {DAMAGED}")
    client = TestClient(app_client.app, raise_server_exceptions=False)
    resp = client.request(
        method, path, json=body, headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert resp.status_code == 500
    assert "4111" not in resp.text


def test_a_bad_request_to_the_sql_routes_is_still_a_400(app_client, admin_token):
    client = TestClient(app_client.app, raise_server_exceptions=False)
    resp = client.post(
        "/sql/execute",
        json={"sql": "SELECT * FROM no_such_table"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 400
