"""POST /graph/edges stores the weight it is given."""

import pytest


@pytest.fixture
def post(app_client, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    for node in ("a", "b"):
        app_client.post("/graph/nodes", json={"label": "n", "node_id": node}, headers=h)

    def send(**extra):
        body = {"source_id": "a", "target_id": "b", "relationship": "r", **extra}
        return app_client.post("/graph/edges", json=body, headers=h)

    return send


@pytest.mark.parametrize("weight", [7.5, 0, -2])
def test_the_weight_is_stored(app_client, admin_token, post, weight):
    assert post(weight=weight).json()["weight"] == weight
    h = {"Authorization": f"Bearer {admin_token}"}
    assert app_client.get("/graph/nodes/a/edges", headers=h).json()["edges"][0]["weight"] == weight


def test_the_default_is_unchanged(post):
    assert post().json()["weight"] == 1.0


@pytest.mark.parametrize("weight", ["2", True, None, [1]])
def test_a_weight_that_is_not_a_number_is_refused(post, weight):
    assert post(weight=weight).status_code == 422
