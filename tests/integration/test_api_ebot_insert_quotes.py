"""An eBot insert whose value a quote would cut short is refused (eDB#341).

`insert name='Ada''s book' into books` stored {"name": "Ada"} and dropped the
rest without an error. Now nothing is inserted and the response says why and
which quote to use instead.
"""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def books(app_client, h):
    columns = [{"name": "name", "col_type": "TEXT"}]
    resp = app_client.post("/sql/tables", json={"name": "books", "columns": columns}, headers=h)
    assert resp.status_code == 200


def _rows(app_client, h):
    return app_client.get("/sql/tables/books", headers=h).json()["rows"]


def test_a_cut_short_value_inserts_nothing_and_says_why(app_client, h, books):
    resp = app_client.post(
        "/ebot/query", json={"text": "insert name='Ada''s book' into books"}, headers=h
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert "The value of 'name' has a ' inside it" in body["error"]
    assert 'Wrap the value in " instead' in body["error"]
    assert _rows(app_client, h) == []


def test_the_other_quote_still_inserts_the_whole_value(app_client, h, books):
    resp = app_client.post(
        "/ebot/query", json={"text": 'insert name="Ada\'s book" into books'}, headers=h
    )
    assert resp.status_code == 200
    assert resp.json()["result"]["success"] is True
    assert [row["name"] for row in _rows(app_client, h)] == ["Ada's book"]
