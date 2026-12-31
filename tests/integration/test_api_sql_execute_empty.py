"""An empty statement is an error, not a success that did nothing."""

import pytest

from edb.core.database import Database


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.mark.parametrize("sql", ["", "   ", "\n\t"])
def test_refused(app_client, h, sql):
    resp = app_client.post("/sql/execute", json={"sql": sql}, headers=h)
    assert (resp.status_code, resp.json()["detail"]) == (400, "sql must not be empty")
    with Database(":memory:") as db, pytest.raises(ValueError, match="must not be empty"):
        db.sql.execute_raw(sql)


def test_a_statement_still_runs(app_client, h):
    resp = app_client.post("/sql/execute", json={"sql": " SELECT 1 AS n "}, headers=h)
    assert resp.json()["rows"] == [{"n": 1}]
