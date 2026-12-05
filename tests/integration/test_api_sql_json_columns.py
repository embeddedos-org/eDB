"""Integration tests: a JSON object or array in a SQL insert or update (eDB#318).

SQLite cannot bind a dict or a list, so POST /sql/tables/{table}/insert answered
400 with the driver's "Error binding parameter" for one. The value is now stored
as JSON text, which is what a JSON column holds and what a caller had to send as
a string before; reads return that text.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def items(app_client, h):
    columns = [
        {"name": "id", "col_type": "INTEGER", "primary_key": True},
        {"name": "meta", "col_type": "JSON"},
    ]
    resp = app_client.post("/sql/tables", json={"name": "items", "columns": columns}, headers=h)
    assert resp.status_code == 200
    return "items"


def rows(app_client, h, table):
    return app_client.get(f"/sql/tables/{table}", headers=h).json()["rows"]


@pytest.mark.parametrize(
    ("value", "stored"),
    [({"a": 1}, '{"a": 1}'), ([1, 2], "[1, 2]"), ('{"a": 1}', '{"a": 1}')],
)
def test_insert_stores_a_json_value(app_client, h, items, value, stored):
    resp = app_client.post(
        f"/sql/tables/{items}/insert", json={"data": {"id": 1, "meta": value}}, headers=h
    )
    assert resp.status_code == 200
    assert rows(app_client, h, items) == [{"id": 1, "meta": stored}]


def test_update_stores_a_json_value(app_client, h, items):
    app_client.post(
        f"/sql/tables/{items}/insert", json={"data": {"id": 1, "meta": "{}"}}, headers=h
    )
    resp = app_client.put(
        f"/sql/tables/{items}/update",
        json={"data": {"meta": {"tags": ["x"]}}, "where": {"id": 1}},
        headers=h,
    )
    assert resp.status_code == 200
    assert rows(app_client, h, items) == [{"id": 1, "meta": '{"tags": ["x"]}'}]
