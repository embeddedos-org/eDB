"""GET /graph/path returns the shortest directed path."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def path(app_client, auth):
    graph = app_client.app.state.edb.database.graph
    for node in "abcd":
        graph.add_node("L", node_id=node)
    for src, dst in ("ab", "bc", "cd", "ac"):
        graph.add_edge(src, dst, "r")

    def get(source, target):
        params = {"source_id": source, "target_id": target}
        return app_client.get("/graph/path", params=params, headers=auth)

    return get


def test_the_path_with_the_fewest_edges(path):
    assert path("a", "d").json() == {"path": ["a", "c", "d"], "length": 2}
    assert path("a", "a").json() == {"path": ["a"], "length": 0}


@pytest.mark.parametrize("ends", [("d", "a"), ("a", "nope"), ("nope", "nope")])
def test_no_path_is_a_404(path, ends):
    response = path(*ends)
    assert (response.status_code, response.json()) == (404, {"detail": "No path found"})
