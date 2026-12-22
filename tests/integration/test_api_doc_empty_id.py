"""An empty doc_id is refused, not replaced by a random one."""

import pytest

from edb.core.database import Database


def test_store():
    with Database(":memory:") as db:
        with pytest.raises(ValueError, match="doc_id must not be empty"):
            db.docs.insert("c", {"n": 1}, doc_id="")
        assert db.docs.list_collections() == []
        assert db.docs.insert("c", {"n": 1}).id
        assert db.docs.insert("c", {"n": 1}, doc_id="a").id == "a"


def test_route(app_client, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    resp = app_client.post("/docs/c", json={"data": {}, "doc_id": ""}, headers=h)
    assert resp.status_code == 422
    assert app_client.post("/docs/c", json={"data": {}, "doc_id": None}, headers=h).status_code == 201
    assert app_client.post("/docs/c", json={"data": {}}, headers=h).json()["id"]
