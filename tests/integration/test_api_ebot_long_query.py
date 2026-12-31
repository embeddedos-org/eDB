"""A query eBot would have to cut is refused; it ran with a shortened value."""

import pytest

from edb.ebot.sanitizer import MAX_QUERY_LENGTH


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_a_cut_value_deletes_nothing(app_client, h):
    sql = app_client.app.state.edb.database.sql
    sql.execute_raw("CREATE TABLE t (k TEXT)")
    head = "delete from t where k="
    kept = "v" * (MAX_QUERY_LENGTH - len(head))
    sql.insert("t", {"k": kept})

    resp = app_client.post("/ebot/query", json={"text": head + kept + "vvv"}, headers=h)

    assert resp.status_code == 422
    assert sql.count("t") == 1


def test_the_longest_query_still_runs(app_client, h):
    head = "find c where k="
    text = head + "v" * (MAX_QUERY_LENGTH - len(head))
    resp = app_client.post("/ebot/query", json={"text": text}, headers=h)
    assert resp.status_code == 200
    assert resp.json()["original_text"] == text
