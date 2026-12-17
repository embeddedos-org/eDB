"""Integration test: eBot reads '' as the empty string in a delete (eDB#467).

`delete from users where name=''` deleted the rows named "'" and kept the
rows whose name is empty.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_delete_where_empty_string_deletes_the_empty_rows(app_client, h):
    table = {
        "name": "users",
        "columns": [
            {"name": "id", "col_type": "INTEGER", "primary_key": True},
            {"name": "name", "col_type": "TEXT"},
        ],
    }
    assert app_client.post("/sql/tables", json=table, headers=h).status_code == 200
    for row in ({"id": 1, "name": ""}, {"id": 2, "name": "'"}, {"id": 3, "name": "ada"}):
        resp = app_client.post("/sql/tables/users/insert", json={"data": row}, headers=h)
        assert resp.status_code == 200, resp.text

    resp = app_client.post(
        "/ebot/query", json={"text": "delete from users where name=''"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["translated_query"]["where"] == {"name": ""}

    rows = app_client.get("/sql/tables/users", headers=h).json()["rows"]
    assert rows == [{"id": 2, "name": "'"}, {"id": 3, "name": "ada"}]


@pytest.mark.parametrize("empty", ["''", '""'])
def test_get_key_with_an_empty_quoted_key_is_refused(app_client, h, empty):
    # The query layer takes no empty key, so the request is refused rather
    # than answered for the key "'" as it was.
    assert app_client.put("/kv/'", json={"value": "quote"}, headers=h).status_code == 200
    resp = app_client.post("/ebot/query", json={"text": f"get key {empty}"}, headers=h)
    assert resp.status_code == 400, resp.text
    assert "Get requires 'key'" in resp.text
