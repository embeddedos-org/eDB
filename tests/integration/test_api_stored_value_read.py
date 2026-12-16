"""A stored value that JSON cannot carry is answered with an error, not a null (eDB#241).

Python's JSON parser accepts NaN, Infinity and nesting past the API's limit, so a
value written outside the API can hold them. GET /kv/{key} answered those as
200 with "value": null (NaN) or a plain 500 (nesting). Now both answer 500 with
the reason, and a value within the limits is unchanged.
"""

import json

import pytest

DEEP = "[" * 500 + "]" * 500


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def db(app_client):
    return app_client.app.state.edb.database


def _kv(db, key, text):
    db.engine.execute(
        "INSERT OR REPLACE INTO _kv (key, value, expires_at) VALUES (?, ?, NULL)", (key, text)
    )
    db.engine.commit()


def _doc(db, collection, doc_id, text):
    db.engine.execute(
        "INSERT INTO _doc_collections (name) VALUES (?) ON CONFLICT DO NOTHING", (collection,)
    )
    db.engine.execute(
        "INSERT INTO _documents (doc_id, collection, data, created_at) VALUES (?, ?, ?, 0)",
        (doc_id, collection, text),
    )
    db.engine.commit()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("NaN", "NaN and Infinity are not valid JSON numbers"),
        ("Infinity", "NaN and Infinity are not valid JSON numbers"),
        ('{"a": [NaN]}', "NaN and Infinity are not valid JSON numbers"),
        (DEEP, "nested more than 100 levels deep"),
    ],
)
def test_a_kv_value_outside_the_limits_is_an_error_with_the_reason(app_client, h, db, text, reason):
    _kv(db, "bad", text)
    resp = app_client.get("/kv/bad", headers=h)
    assert resp.status_code == 500
    assert resp.json()["detail"].startswith("stored value cannot be returned as JSON: ")
    assert reason in resp.json()["detail"]
    # No null, and not the stored text.
    assert '"value"' not in resp.text


def test_a_kv_value_within_the_limits_is_unchanged(app_client, h, db):
    _kv(db, "ok", json.dumps({"n": [1, 2.5, None, True, "x"]}))
    resp = app_client.get("/kv/ok", headers=h)
    assert resp.status_code == 200
    assert resp.json() == {"key": "ok", "value": {"n": [1, 2.5, None, True, "x"]}}


def test_nesting_at_the_limit_is_still_returned(app_client, h, db):
    # The root is depth 0, so 101 nested lists (innermost at depth 100) are
    # accepted; 102 (innermost at depth 101) are refused.
    _kv(db, "edge", "[" * 101 + "]" * 101)
    assert app_client.get("/kv/edge", headers=h).status_code == 200
    _kv(db, "over", "[" * 102 + "]" * 102)
    assert app_client.get("/kv/over", headers=h).status_code == 500


PREFIX = "stored value cannot be returned as JSON: "


@pytest.mark.parametrize("depth", [1100, 5000])
def test_a_kv_value_too_deep_to_parse_is_an_error_not_a_crash(app_client, h, db, depth):
    # Whether json.loads() raises RecursionError at this depth depends on the Python
    # version (it does on 3.11, not on 3.12), so either path must give the same 500.
    _kv(db, "huge", "[" * depth + "]" * depth)
    resp = app_client.get("/kv/huge", headers=h)
    assert resp.status_code == 500
    assert resp.json()["detail"].startswith(PREFIX)


def test_a_document_too_deep_to_parse_is_an_error_not_a_crash(app_client, h, db):
    # The document path names the document (eDB#241 review); the RecursionError
    # path does not. Either is the same 500, so accept both.
    _doc(db, "huge", "d1", '{"a": ' + "[" * 1100 + "]" * 1100 + "}")
    resp = app_client.get("/docs/huge/d1", headers=h)
    assert resp.status_code == 500
    assert resp.json()["detail"].startswith(
        (PREFIX, "stored value in document 'd1' cannot be returned as JSON: ")
    )


def test_a_recursion_error_from_the_read_is_the_nested_too_deep_error(app_client, h, monkeypatch):
    # Forces the RecursionError path, so it is covered on every Python version.
    def boom(key):
        raise RecursionError("deep")

    monkeypatch.setattr(app_client.app.state.edb.database.kv, "get", boom)
    resp = app_client.get("/kv/anything", headers=h)
    assert resp.status_code == 500
    assert resp.json()["detail"] == PREFIX + "nested too deep to read"


def test_a_document_recursion_error_is_the_nested_too_deep_error(app_client, h, monkeypatch):
    def boom(collection, doc_id):
        raise RecursionError("deep")

    monkeypatch.setattr(app_client.app.state.edb.database.docs, "find_by_id", boom)
    resp = app_client.get("/docs/any/d1", headers=h)
    assert resp.status_code == 500
    assert resp.json()["detail"] == PREFIX + "nested too deep to read"


def test_nesting_past_the_limit_is_refused_even_where_it_used_to_be_served(app_client, h, db):
    # Master served 150 and 250 levels as 200. They are past MAX_JSON_DEPTH, so they are
    # now refused on read as well (a deliberate tightening; see the CHANGELOG).
    _kv(db, "served_before", "[" * 150 + "]" * 150)
    resp = app_client.get("/kv/served_before", headers=h)
    assert resp.status_code == 500
    assert "nested more than 100 levels deep" in resp.json()["detail"]


def test_a_missing_kv_key_is_still_404(app_client, h):
    assert app_client.get("/kv/no-such-key", headers=h).status_code == 404


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ('{"a": NaN}', "NaN and Infinity are not valid JSON numbers"),
        ('{"a": ' + "[" * 500 + "]" * 500 + "}", "nested more than 100 levels deep"),
    ],
)
def test_a_document_outside_the_limits_is_an_error_with_the_reason(app_client, h, db, text, reason):
    _doc(db, "bad", "d1", text)
    resp = app_client.get("/docs/bad/d1", headers=h)
    assert resp.status_code == 500
    assert reason in resp.json()["detail"]


def test_a_document_within_the_limits_is_unchanged(app_client, h, db):
    _doc(db, "ok", "d1", json.dumps({"name": "ada", "tags": ["x"]}))
    resp = app_client.get("/docs/ok/d1", headers=h)
    assert resp.status_code == 200
    assert resp.json()["data"] == {"name": "ada", "tags": ["x"]}


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("NaN", "NaN and Infinity are not valid JSON numbers"),
        (DEEP, "nested more than 100 levels deep"),
    ],
)
def test_a_find_over_a_document_outside_the_limits_is_an_error(app_client, h, db, text, reason):
    _doc(db, "bad_find", "d1", text)
    resp = app_client.post("/docs/bad_find/find", json={}, headers=h)
    assert resp.status_code == 500
    assert reason in resp.json()["detail"]
    assert '"documents"' not in resp.text


def test_a_find_in_another_collection_is_unaffected(app_client, h, db):
    _doc(db, "bad_find_two", "d1", "NaN")
    _doc(db, "fine_find", "d2", json.dumps({"ok": True}))
    resp = app_client.post("/docs/fine_find/find", json={}, headers=h)
    assert resp.status_code == 200
    assert resp.json()["count"] == 1


def test_a_merge_update_that_returns_a_stored_value_outside_the_limits_is_an_error(
    app_client, h, db
):
    # A merge returns the stored data under the new fields, so the stored value
    # is refused too (eDB#241 review).
    deep_object = '{"a":' * 150 + "1" + "}" * 150  # an object nested 150 levels deep
    _doc(db, "bad_merge", "d1", deep_object)
    resp = app_client.put("/docs/bad_merge/d1", json={"data": {"x": 1}, "merge": True}, headers=h)
    assert resp.status_code == 500
    assert "nested more than 100 levels deep" in resp.json()["detail"]
    assert "'d1'" in resp.json()["detail"]


def test_an_ebot_result_with_a_stored_value_outside_the_limits_is_an_error(
    app_client, h, monkeypatch
):
    from edb.query.models import QueryType, UnifiedQueryResult
    from edb.query.planner import QueryPlanner

    def nan_result(self, query):
        return UnifiedQueryResult(
            success=True, query_type=QueryType.KV, data=[{"v": float("nan")}]
        )

    monkeypatch.setattr(QueryPlanner, "execute", nan_result)
    resp = app_client.post("/ebot/query", json={"text": "show all items"}, headers=h)
    assert resp.status_code == 500
    assert "NaN and Infinity are not valid JSON numbers" in resp.json()["detail"]
