"""Text that is not valid Unicode is refused, not stored where no response can carry it."""

import json

import pytest

from edb.query.parser import QueryParseError, QueryParser


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}


@pytest.mark.parametrize("value", ["\ud800", ["x\udc00"], {"\ud800": 1}, {"a": {"b": "\ud83d"}}])
@pytest.mark.parametrize(
    ("method", "path", "wrap"),
    [
        ("POST", "/docs/c", lambda v: {"data": {"v": v}}),
        ("PUT", "/kv/k", lambda v: {"value": v}),
        ("POST", "/graph/nodes", lambda v: {"label": "n", "properties": {"v": v}}),
    ],
)
def test_refused_and_nothing_stored(app_client, h, method, path, wrap, value):
    resp = app_client.request(method, path, content=json.dumps(wrap(value)), headers=h)
    assert resp.status_code == 422
    assert app_client.post("/docs/c/find", json={}, headers=h).json()["documents"] == []
    assert app_client.get("/kv/keys", headers=h).json()["keys"] == []
    assert app_client.get("/graph/nodes", headers=h).json()["nodes"] == []


def test_a_username_is_a_422_that_can_be_sent(app_client, h):
    body = {"username": "ab\ud800", "password": "Good@12345678!"}
    resp = app_client.post("/auth/register", content=json.dumps(body), headers=h)
    assert resp.status_code == 422
    assert "\\ud800" in resp.json()["detail"][0]["input"]


def test_a_whole_pair_is_an_ordinary_character(app_client, h):
    body = r'{"value": "\ud83d\ude00"}'
    assert app_client.put("/kv/k", content=body, headers=h).status_code == 200
    assert app_client.get("/kv/k", headers=h).json()["value"] == "\U0001f600"


def test_query_layer():
    query = {"type": "kv", "action": "set", "key": "k", "value": "\ud800"}
    with pytest.raises(QueryParseError, match="surrogate"):
        QueryParser().parse(query)
