# SPDX-License-Identifier: MIT
"""The /docs routes end to end: 404s, merge vs replace, permissions, round trips.

test_api.py's test_document_crud walks only the happy path (insert, get, merge,
delete) and checks status codes. Nothing at the API level pins the 404 of
GET, PUT and DELETE for a missing document, that PUT with merge=false
replaces the document, that PUT keeps id and created_at, that re-POSTing an
id replaces it, that GET /docs/collections lists what was written, or that a
read-only user can read documents but not write or delete them.
"""

import pytest

READER_PASSWORD = "Reader@12345678!"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def h(admin_token):
    return _auth(admin_token)


@pytest.fixture
def reader_h(app_client):
    resp = app_client.post(
        "/auth/register",
        json={"username": "docreader", "password": READER_PASSWORD, "role": "read_only"},
    )
    assert resp.status_code == 201, resp.text
    resp = app_client.post(
        "/auth/login", json={"username": "docreader", "password": READER_PASSWORD}
    )
    assert resp.status_code == 200, resp.text
    return _auth(resp.json()["access_token"])


@pytest.fixture
def note(app_client, h):
    resp = app_client.post(
        "/docs/notes", json={"data": {"title": "t", "tags": ["a"]}, "doc_id": "n1"}, headers=h
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_insert_returns_the_document_with_the_given_id(note):
    assert set(note) == {"id", "collection", "data", "created_at"}
    assert note["id"] == "n1"
    assert note["collection"] == "notes"
    assert note["data"] == {"title": "t", "tags": ["a"]}
    assert isinstance(note["created_at"], float)


@pytest.mark.parametrize(
    ("method", "body"),
    [("get", None), ("put", {"data": {"x": 1}}), ("delete", None)],
)
def test_a_missing_document_is_404(app_client, h, note, method, body):
    kwargs = {"headers": h}
    if body is not None:
        kwargs["json"] = body
    resp = getattr(app_client, method)("/docs/notes/missing", **kwargs)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Document not found"


def test_put_on_a_missing_document_does_not_create_it(app_client, h):
    resp = app_client.put("/docs/notes/ghost", json={"data": {"x": 1}}, headers=h)
    assert resp.status_code == 404
    assert app_client.get("/docs/notes/ghost", headers=h).status_code == 404
    assert app_client.post("/docs/notes/find", json={}, headers=h).json()["count"] == 0


def test_a_deleted_document_is_gone_and_a_second_delete_is_404(app_client, h, note):
    assert app_client.delete("/docs/notes/n1", headers=h).json() == {"deleted": True}
    assert app_client.get("/docs/notes/n1", headers=h).status_code == 404
    assert app_client.delete("/docs/notes/n1", headers=h).status_code == 404


def test_put_merges_by_default_and_keeps_id_and_created_at(app_client, h, note):
    resp = app_client.put("/docs/notes/n1", json={"data": {"title": "new"}}, headers=h)
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"] == {"title": "new", "tags": ["a"]}
    assert body["id"] == "n1"
    assert body["created_at"] == note["created_at"]
    assert app_client.get("/docs/notes/n1", headers=h).json() == body


def test_put_with_merge_false_replaces_the_whole_document(app_client, h, note):
    resp = app_client.put(
        "/docs/notes/n1", json={"data": {"only": True}, "merge": False}, headers=h
    )
    assert resp.status_code == 200
    assert resp.json()["data"] == {"only": True}
    assert app_client.get("/docs/notes/n1", headers=h).json()["data"] == {"only": True}


def test_posting_an_existing_id_replaces_the_document(app_client, h, note):
    resp = app_client.post(
        "/docs/notes", json={"data": {"title": "second"}, "doc_id": "n1"}, headers=h
    )
    assert resp.status_code == 201
    assert app_client.get("/docs/notes/n1", headers=h).json()["data"] == {"title": "second"}
    assert app_client.post("/docs/notes/find", json={}, headers=h).json()["count"] == 1


def test_collections_lists_every_collection_written_to(app_client, h, note):
    app_client.post("/docs/events", json={"data": {"n": 1}}, headers=h)
    resp = app_client.get("/docs/collections", headers=h)
    assert resp.status_code == 200
    assert sorted(resp.json()["collections"]) == ["events", "notes"]


def test_unicode_collection_and_values_round_trip(app_client, h):
    data = {"name": "café", "jp": "日本語", "emoji": "\U0001f600", "kéy": 1}
    resp = app_client.post("/docs/cafés", json={"data": data, "doc_id": "é1"}, headers=h)
    assert resp.status_code == 201, resp.text
    got = app_client.get("/docs/cafés/é1", headers=h)
    assert got.status_code == 200
    assert got.json()["data"] == data
    assert got.json()["collection"] == "cafés"
    found = app_client.post("/docs/cafés/find", json={"filter": {"jp": "日本語"}}, headers=h)
    assert [d["id"] for d in found.json()["documents"]] == ["é1"]


def test_find_matches_a_nested_object_filter_exactly(app_client, h):
    for doc_id, data in [("a", {"p": {"x": 1, "y": [1, 2]}}), ("b", {"p": {"x": 1}})]:
        app_client.post("/docs/shapes", json={"data": data, "doc_id": doc_id}, headers=h)
    resp = app_client.post(
        "/docs/shapes/find", json={"filter": {"p": {"x": 1, "y": [1, 2]}}}, headers=h
    )
    assert [d["id"] for d in resp.json()["documents"]] == ["a"]


@pytest.mark.parametrize("data", [[1, 2], "text", 5, None])
def test_insert_refuses_data_that_is_not_an_object(app_client, h, data):
    resp = app_client.post("/docs/notes", json={"data": data}, headers=h)
    assert resp.status_code == 422
    assert app_client.get("/docs/collections", headers=h).json()["collections"] == []


def test_a_read_only_user_can_read_documents(app_client, note, reader_h):
    assert app_client.get("/docs/notes/n1", headers=reader_h).json()["data"]["title"] == "t"
    found = app_client.post("/docs/notes/find", json={}, headers=reader_h)
    assert found.status_code == 200 and found.json()["count"] == 1
    assert app_client.get("/docs/collections", headers=reader_h).status_code == 200


def test_a_read_only_user_cannot_write_or_delete_documents(app_client, h, note, reader_h):
    assert (
        app_client.post("/docs/notes", json={"data": {"x": 1}}, headers=reader_h).status_code == 403
    )
    assert (
        app_client.put(
            "/docs/notes/n1", json={"data": {"title": "x"}}, headers=reader_h
        ).status_code
        == 403
    )
    assert app_client.delete("/docs/notes/n1", headers=reader_h).status_code == 403
    # Nothing changed.
    assert app_client.get("/docs/notes/n1", headers=h).json()["data"] == note["data"]
    assert app_client.post("/docs/notes/find", json={}, headers=h).json()["count"] == 1


def test_the_document_routes_need_a_token(app_client, note):
    assert app_client.get("/docs/notes/n1").status_code == 401
    assert app_client.post("/docs/notes", json={"data": {"x": 1}}).status_code == 401
    assert app_client.delete("/docs/notes/n1").status_code == 401
