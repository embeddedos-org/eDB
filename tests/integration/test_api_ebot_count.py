"""POST /ebot/query counts a SQL table as a table and reads the name after
filler words (eDB#384)."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def users(app_client, h):
    columns = [{"name": "id", "col_type": "INTEGER", "primary_key": True}]
    resp = app_client.post("/sql/tables", json={"name": "users", "columns": columns}, headers=h)
    assert resp.status_code == 200
    for i in (1, 2):
        app_client.post("/sql/tables/users/insert", json={"data": {"id": i}}, headers=h)


def _ask(app_client, h, text):
    resp = app_client.post("/ebot/query", json={"text": text}, headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_how_many_rows_a_table_has(app_client, h, users):
    # It answered {"count": 0}: a document count of a collection called users.
    body = _ask(app_client, h, "how many users")
    assert body["translated_query"] == {"type": "sql", "action": "count", "table": "users"}
    assert body["result"]["data"] == {"count": 2}


def test_show_me_all_users_reads_the_users_table(app_client, h, users):
    # It queried a table called "me" and failed.
    body = _ask(app_client, h, "Show me all users")
    assert body["translated_query"]["table"] == "users"
    assert [row["id"] for row in body["result"]["data"]] == [1, 2]


def test_a_collection_is_still_counted_as_a_collection(app_client, h):
    app_client.post("/docs/events", json={"data": {"n": 1}}, headers=h)
    body = _ask(app_client, h, "how many events")
    assert body["translated_query"]["type"] == "document"
    assert body["result"]["data"] == {"count": 1}


def test_a_table_list_that_cannot_be_read_falls_back_to_a_document_count(
    app_client, h, users, monkeypatch, caplog
):
    import sqlite3

    state = app_client.app.state.edb

    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(state.database.sql, "list_tables", locked)
    body = _ask(app_client, h, "how many users")
    assert body["translated_query"]["type"] == "document"
    assert "eBot could not list the SQL tables" in caplog.text
