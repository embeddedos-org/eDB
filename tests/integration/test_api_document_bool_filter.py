"""POST /docs/{collection}/find and eBot's find keep true and 1 apart (eDB#340)."""

import pytest


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def flags(app_client, h):
    for name, value in [("bool_true", True), ("int_one", 1), ("bool_false", False)]:
        resp = app_client.post(
            "/docs/flags", json={"data": {"name": name, "enabled": value}}, headers=h
        )
        assert resp.status_code in (200, 201), resp.text


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [(1, ["int_one"]), (True, ["bool_true"]), (False, ["bool_false"])],
)
def test_find_route(app_client, h, flags, wanted, expected):
    resp = app_client.post("/docs/flags/find", json={"filter": {"enabled": wanted}}, headers=h)
    assert resp.status_code == 200, resp.text
    assert sorted(d["data"]["name"] for d in resp.json()["documents"]) == expected


def test_ebot_find_with_a_number(app_client, h, flags):
    resp = app_client.post(
        "/ebot/query", json={"text": "find in flags where enabled = 1"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["success"] is True, result
    assert [d["data"]["name"] for d in result["data"]] == ["int_one"]
    assert result["row_count"] == 1
