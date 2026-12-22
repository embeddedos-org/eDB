"""POST /sql/tables says which column is malformed, and how."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.mark.parametrize(
    ("column", "reason"),
    [
        ({"name": "a", "col_type": "FOO"}, "'FOO' is not a valid ColumnType"),
        ({"name": "a"}, "'col_type'"),
        ({"name": 5, "col_type": "TEXT"}, "name must be a string"),
        ({"name": "a", "col_type": "TEXT", "size": 3}, "'size'"),
    ],
)
def test_the_column_is_named(app_client, h, column, reason):
    resp = app_client.post("/sql/tables", json={"name": "t", "columns": [column]}, headers=h)
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith(f"Invalid column definition {column!r}: ")
    assert reason in resp.json()["detail"]


def test_a_valid_table_is_unchanged(app_client, h):
    column = {"name": "a", "col_type": "INTEGER", "primary_key": True}
    resp = app_client.post("/sql/tables", json={"name": "t", "columns": [column]}, headers=h)
    assert resp.status_code == 200
    assert app_client.get("/sql/tables", headers=h).json() == {"tables": ["t"]}
