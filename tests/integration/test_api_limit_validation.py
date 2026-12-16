"""Integration tests for limit/offset validation on the paged GET routes (eDB#210).

GET /sql/tables/{table} and GET /admin/audit used to pass any integer to
SQLite: limit=-1 returned every row, and a value past the 64-bit range raised
OverflowError (a 500 on /admin/audit).
"""

import pytest

PATHS = ["/sql/tables/numbers", "/admin/audit", "/kv/keys"]
OUT_OF_RANGE = [
    {"limit": -1},
    {"limit": 0},
    {"limit": 1001},
    {"limit": 2**63},
    {"offset": -1},
    {"offset": 2**63},
]


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def numbers(app_client, h):
    """A table ``numbers`` holding ids 1 to 5, and a document collection ``numbers``
    holding documents d1 to d5, so the select and find routes page over real data."""
    columns = [{"name": "id", "col_type": "INTEGER", "primary_key": True}]
    resp = app_client.post("/sql/tables", json={"name": "numbers", "columns": columns}, headers=h)
    assert resp.status_code == 200
    for i in range(1, 6):
        app_client.post("/sql/tables/numbers/insert", json={"data": {"id": i}}, headers=h)
        app_client.post("/docs/numbers", json={"data": {"n": i}, "doc_id": f"d{i}"}, headers=h)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("params", OUT_OF_RANGE)
def test_out_of_range_limit_or_offset_returns_422(app_client, h, numbers, path, params):
    assert app_client.get(path, params=params, headers=h).status_code == 422


def test_table_rows_can_still_be_paged(app_client, h, numbers):
    resp = app_client.get("/sql/tables/numbers", params={"limit": 2, "offset": 1}, headers=h)
    assert resp.status_code == 200
    assert [row["id"] for row in resp.json()["rows"]] == [2, 3]


def test_audit_log_can_still_be_paged(app_client, h, numbers):
    first_two = app_client.get("/admin/audit", params={"limit": 2}, headers=h).json()["logs"]
    second = app_client.get("/admin/audit", params={"limit": 1, "offset": 1}, headers=h).json()[
        "logs"
    ]
    assert len(first_two) == 2
    assert [log["id"] for log in second] == [first_two[1]["id"]]


# The request bodies of POST .../select and POST .../find take the same range as
# the GET routes (eDB#216): SelectRequest had no bounds at all, so {"limit": -1}
# returned every row, and DocumentFilterRequest accepted limit 0.
BODY_PATHS = ["/sql/tables/numbers/select", "/docs/numbers/find"]


@pytest.mark.parametrize("path", BODY_PATHS)
@pytest.mark.parametrize("body", OUT_OF_RANGE)
def test_out_of_range_limit_or_offset_in_a_body_returns_422(app_client, h, numbers, path, body):
    assert app_client.post(path, json=body, headers=h).status_code == 422


@pytest.mark.parametrize("path", BODY_PATHS)
@pytest.mark.parametrize("body", [{}, {"limit": 1000, "offset": 0}, {"limit": 1}])
def test_in_range_or_absent_limit_in_a_body_is_accepted(app_client, h, numbers, path, body):
    assert app_client.post(path, json=body, headers=h).status_code == 200


# A body's limit and offset must be JSON integers (eDB#299): true, 1.0 and "2"
# were converted, so {"limit": true} returned one row and {"offset": "1"}
# skipped one.
NOT_AN_INT = [
    {"limit": True},
    {"limit": False},
    {"limit": 1.0},
    {"limit": "2"},
    {"offset": True},
    {"offset": False},
    {"offset": 0.0},
    {"offset": "1"},
]


@pytest.mark.parametrize("path", BODY_PATHS)
@pytest.mark.parametrize("body", NOT_AN_INT)
def test_a_body_limit_or_offset_that_is_not_an_int_returns_422(app_client, h, numbers, path, body):
    assert app_client.post(path, json=body, headers=h).status_code == 422


# Only the bodies are strict: a query string is always text, so the GET routes
# still take ?limit=2.
def test_get_routes_still_take_a_limit_from_the_query_string(app_client, h, numbers):
    resp = app_client.get("/sql/tables/numbers", params={"limit": "2"}, headers=h)
    assert resp.status_code == 200
    assert len(resp.json()["rows"]) == 2


def test_select_body_can_still_be_paged(app_client, h, numbers):
    body = {"limit": 2, "offset": 1, "order_by": "id"}
    resp = app_client.post("/sql/tables/numbers/select", json=body, headers=h)
    assert resp.status_code == 200
    assert [row["id"] for row in resp.json()["rows"]] == [2, 3]


def test_find_body_can_still_be_paged(app_client, h, numbers):
    resp = app_client.post("/docs/numbers/find", json={"limit": 2, "offset": 1}, headers=h)
    assert resp.status_code == 200
    assert [doc["id"] for doc in resp.json()["documents"]] == ["d2", "d3"]


# The GET routes take the range as query parameters; the published schema must
# still advertise it, not only enforce it.
@pytest.mark.parametrize(
    "path", ["/sql/tables/{table_name}", "/admin/audit", "/graph/nodes", "/kv/keys"]
)
def test_get_routes_publish_the_paging_range(app_client, path):
    parameters = app_client.get("/openapi.json").json()["paths"][path]["get"]["parameters"]
    schema = {p["name"]: p["schema"] for p in parameters}
    assert (schema["limit"]["minimum"], schema["limit"]["maximum"]) == (1, 1000)
    assert schema["limit"]["default"] == 100
    assert (schema["offset"]["minimum"], schema["offset"]["maximum"]) == (0, 2**63 - 1)
    assert schema["offset"]["default"] == 0


# GET /kv/keys returned every key in one response and ignored limit/offset
# (eDB#260). It now pages like the other GET routes, in key order.
@pytest.fixture
def many_keys(app_client):
    """250 keys, k000 to k249, written through the store to keep the test fast."""
    kv = app_client.app.state.edb.database.kv
    kv.set_many({f"k{i:03d}": i for i in range(250)})
    return [f"k{i:03d}" for i in range(250)]


def test_kv_keys_returns_one_page_by_default(app_client, h, many_keys):
    resp = app_client.get("/kv/keys", headers=h)
    assert resp.status_code == 200
    assert resp.json()["keys"] == many_keys[:100]


def test_kv_keys_pages_cover_every_key_once(app_client, h, many_keys):
    seen = []
    for offset in range(0, 300, 100):
        resp = app_client.get("/kv/keys", params={"limit": 100, "offset": offset}, headers=h)
        assert resp.status_code == 200
        seen.extend(resp.json()["keys"])
    assert seen == many_keys


def test_ebot_list_keys_returns_one_page(app_client, h, many_keys):
    # eBot's "list keys" returned every key in one response (eDB#280).
    resp = app_client.post("/ebot/query", json={"text": "list keys"}, headers=h)
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["success"] is True
    assert (result["data"], result["row_count"]) == (many_keys[:100], 100)
    # The response says the store holds more than this page.
    assert result["metadata"] == {"limit": 100, "offset": 0, "truncated": True}


def test_ebot_select_and_find_return_one_page(app_client, h):
    # eBot's "show all <table>" and "find <collection> where ..." returned every
    # row and every document in one response (eDB#298).
    db = app_client.app.state.edb.database
    db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY)")
    db.sql.insert_many("items", [{"id": i} for i in range(150)])
    for i in range(150):
        db.docs.insert("notes", {"i": i, "kind": "a"}, doc_id=f"d{i:03}")
    for text in ("show all items", "find notes where kind=a"):
        resp = app_client.post("/ebot/query", json={"text": text}, headers=h)
        assert resp.status_code == 200, text
        result = resp.json()["result"]
        assert result["success"] is True, text
        assert result["row_count"] == 100, text
        assert result["metadata"]["truncated"] is True, text
        assert (result["metadata"]["limit"], result["metadata"]["offset"]) == (100, 0)


def test_kv_keys_pages_within_a_prefix(app_client, h, many_keys):
    params = {"prefix": "k1", "limit": 3, "offset": 98}
    resp = app_client.get("/kv/keys", params=params, headers=h)
    assert resp.status_code == 200
    assert resp.json()["keys"] == ["k198", "k199"]
