"""The paged GET routes say whether more rows follow."""

import pytest


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def filled(app_client):
    state = app_client.app.state.edb
    state.database.engine.execute("CREATE TABLE t (v INTEGER)")
    for i in range(3):
        state.database.sql.insert("t", {"v": i})
        state.database.graph.add_node("L", node_id=str(i))
        state.audit.log("page", "test")
    return app_client


@pytest.mark.parametrize(
    ("path", "rows"),
    [("/sql/tables/t", "rows"), ("/graph/nodes", "nodes"), ("/admin/audit?event_type=page", "logs")],
)
def test_truncated(filled, auth, path, rows):
    def page(**params):
        body = filled.get(path, params={"event_type": "page", **params}, headers=auth).json()
        return len(body[rows]), body["truncated"]

    assert page(limit=2) == (2, True)
    assert page(limit=2, offset=2) == (1, False)
    assert page(limit=3) == (3, False)
    assert page(limit=1000) == (3, False)
