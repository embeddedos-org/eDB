"""Integration tests: the SQL routes return a BLOB value as JSON (eDB#463).

A row's bytes went to the response encoder as they were, which decodes them as
UTF-8: any other bytes were a 500, on every read of the table and on a
RETURNING write that was already committed. A BLOB is now {"$base64": "..."}.
"""

import base64

import pytest

PNG = bytes.fromhex("89504e47")


def blob(data: bytes) -> dict[str, str]:
    return {"$base64": base64.b64encode(data).decode("ascii")}


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def execute(app_client, h, sql):
    return app_client.post("/sql/execute", json={"sql": sql}, headers=h)


@pytest.fixture
def files(app_client, h):
    """Table files: 1 holds UTF-8 bytes, 2 bytes that are not UTF-8, 3 NULL, 4 none."""
    columns = [
        {"name": "id", "col_type": "INTEGER", "primary_key": True},
        {"name": "body", "col_type": "BLOB"},
        {"name": "name", "col_type": "TEXT"},
    ]
    resp = app_client.post("/sql/tables", json={"name": "files", "columns": columns}, headers=h)
    assert resp.status_code == 200
    sql = (
        "INSERT INTO files VALUES (1, x'4869', 'Hi'), (2, x'89504e47', 'png'),"
        " (3, NULL, 'none'), (4, x'', 'empty')"
    )
    assert execute(app_client, h, sql).status_code == 200
    return "files"


EXPECTED = [
    {"id": 1, "body": blob(b"Hi"), "name": "Hi"},
    {"id": 2, "body": blob(PNG), "name": "png"},
    {"id": 3, "body": None, "name": "none"},
    {"id": 4, "body": blob(b""), "name": "empty"},
]


def test_get_table_data_returns_blobs_as_base64_objects(app_client, h, files):
    resp = app_client.get(f"/sql/tables/{files}", headers=h)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"columns": ["id", "body", "name"], "rows": EXPECTED, "row_count": 4}


def test_select_returns_blobs_as_base64_objects(app_client, h, files):
    resp = app_client.post(f"/sql/tables/{files}/select", json={"order_by": "id"}, headers=h)
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == EXPECTED


def test_execute_returns_blobs_as_base64_objects(app_client, h, files):
    resp = execute(app_client, h, "SELECT id, body, name FROM files ORDER BY id")
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == EXPECTED
    assert resp.json()["columns"] == ["id", "body", "name"]


def test_execute_returns_a_blob_expression(app_client, h):
    resp = execute(app_client, h, "SELECT x'00ff10' AS b, zeroblob(2) AS z")
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [{"b": blob(b"\x00\xff\x10"), "z": blob(b"\x00\x00")}]


def test_the_base64_decodes_to_the_stored_bytes(app_client, h, files):
    rows = app_client.get(f"/sql/tables/{files}", headers=h).json()["rows"]
    assert base64.b64decode(rows[1]["body"]["$base64"]) == PNG


def test_a_returning_write_of_a_blob_answers_200_and_is_written_once(app_client, h, files):
    resp = execute(app_client, h, "INSERT INTO files VALUES (5, x'ff', 'x') RETURNING body")
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [{"body": blob(b"\xff")}]
    count = execute(app_client, h, "SELECT count(*) AS n FROM files WHERE id = 5")
    assert count.json()["rows"] == [{"n": 1}]


def test_text_that_looks_like_base64_stays_a_string(app_client, h, files):
    execute(app_client, h, "INSERT INTO files VALUES (6, NULL, 'SGk=')")
    resp = app_client.post(f"/sql/tables/{files}/select", json={"where": {"id": 6}}, headers=h)
    assert resp.json()["rows"] == [{"id": 6, "body": None, "name": "SGk="}]


def test_ebot_returns_blobs_as_base64_objects(app_client, h, files):
    resp = app_client.post("/ebot/query", json={"text": f"show all {files}"}, headers=h)
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["success"] is True
    assert sorted(result["data"], key=lambda row: row["id"]) == EXPECTED


def test_ebot_count_of_a_table_with_blobs_is_unchanged(app_client, h, files):
    resp = app_client.post("/ebot/query", json={"text": f"count {files}"}, headers=h)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["data"] == {"count": 4}

