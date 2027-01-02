"""Every route that audits a signed-in user records the username."""

import re
from pathlib import Path

import pytest

import edb.api.routes


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def test_each_kind_of_entry_has_the_username(app_client, auth):
    column = {"name": "v", "col_type": "TEXT"}
    app_client.put("/kv/a", json={"value": 1}, headers=auth)
    app_client.post("/docs/c", json={"data": {}}, headers=auth)
    app_client.post("/sql/tables", json={"name": "t", "columns": [column]}, headers=auth)
    app_client.post("/sql/tables/t/insert", json={"data": {"v": "x"}}, headers=auth)
    app_client.post("/ebot/query", json={"text": "show all t"}, headers=auth)
    logs = app_client.get("/admin/audit?limit=5", headers=auth).json()["logs"]
    assert {entry["action"]: entry["username"] for entry in logs} == {
        "kv_set": "admin",
        "doc_insert": "admin",
        "table_created": "admin",
        "sql_insert": "admin",
        "nl_query_executed": "admin",
    }


def test_no_route_passes_the_id_without_the_name():
    for path in Path(edb.api.routes.__file__).parent.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r'user_id=user\.get\("sub"\),\n(?! +username=)', text), path.name
