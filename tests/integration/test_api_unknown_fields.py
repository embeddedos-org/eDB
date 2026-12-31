"""A field the route does not know is refused, not ignored."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.mark.parametrize(
    ("method", "path", "body", "field"),
    [
        ("PUT", "/kv/a", {"value": 1, "tll": 60}, "tll"),
        ("POST", "/docs/c", {"data": {}, "id": "x"}, "id"),
        ("POST", "/docs/c/find", {"fliter": {"a": 2}}, "fliter"),
        ("POST", "/graph/nodes", {"label": "L", "id": "x"}, "id"),
        ("POST", "/graph/traverse", {"start_id": "a", "dept": 3}, "dept"),
        ("POST", "/sql/tables/t/select", {"order": "v"}, "order"),
        ("POST", "/sql/execute", {"sql": "SELECT 1", "parms": []}, "parms"),
    ],
)
def test_an_unknown_field_is_a_422(app_client, auth, method, path, body, field):
    response = app_client.request(method, path, json=body, headers=auth)
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert (error["type"], error["loc"]) == ("extra_forbidden", ["body", field])
