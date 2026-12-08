"""The paged GET routes refuse a limit or offset that is not a whole number (eDB#302).

A query string is always text; "1.0" was read as 1, so ?limit=1.0 meant a
limit of 1. The JSON bodies already refuse 1.0 (eDB#299); the query strings now
refuse it too, and every whole number is accepted as before.
"""

import pytest

ROUTES = ["/sql/tables/numbers", "/admin/audit", "/kv/keys", "/graph/nodes"]


@pytest.fixture
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def numbers(app_client, h):
    resp = app_client.post(
        "/sql/tables",
        json={"name": "numbers", "columns": [{"name": "n", "col_type": "INTEGER"}]},
        headers=h,
    )
    assert resp.status_code == 200


@pytest.mark.parametrize("path", ROUTES)
@pytest.mark.parametrize("field", ["limit", "offset"])
@pytest.mark.parametrize("text", ["1.0", "5.", "1e2", "0x10", " 5", "5 ", "5\n", "1_0", "five", ""])
def test_text_that_is_not_a_whole_number_is_refused(app_client, h, numbers, path, field, text):
    resp = app_client.get(path, params={field: text}, headers=h)
    assert resp.status_code == 422, resp.text
    [error] = resp.json()["detail"]
    assert error["loc"] == ["query", field]
    # One error type for all of them, including those master refused already
    # with int_parsing ("5.", "1e2", "0x10", "five", "").
    assert error["type"] == "value_error"
    assert error["msg"] == "Value error, must be a whole number"


@pytest.mark.parametrize("path", ROUTES)
@pytest.mark.parametrize("text", ["+5", "05", "5"])
def test_a_whole_number_with_a_plus_sign_or_leading_zero_is_accepted(
    app_client, h, numbers, path, text
):
    # "+5" is an unambiguous integer and master accepted it.
    assert app_client.get(path, params={"limit": text}, headers=h).status_code == 200


@pytest.mark.parametrize("path", ROUTES)
def test_a_whole_number_is_still_accepted(app_client, h, numbers, path):
    assert app_client.get(path, params={"limit": "5", "offset": "0"}, headers=h).status_code == 200


@pytest.mark.parametrize("path", ROUTES)
def test_a_negative_offset_still_gets_the_range_error(app_client, h, numbers, path):
    resp = app_client.get(path, params={"offset": "-1"}, headers=h)
    assert resp.status_code == 422
    [error] = resp.json()["detail"]
    assert error["type"] == "greater_than_equal"


# The JSON bodies keep their own rule (eDB#299): a JSON integer only. The text
# check is for query strings, so a string in a body gets the standard
# "valid integer" error, not "must be a whole number".
@pytest.mark.parametrize("path", ["/sql/tables/numbers/select", "/docs/numbers/find"])
@pytest.mark.parametrize("field", ["limit", "offset"])
@pytest.mark.parametrize("value", ["2", "2.0", "five"])
def test_a_string_in_a_body_gets_the_integer_error(app_client, h, numbers, path, field, value):
    resp = app_client.post(path, json={field: value}, headers=h)
    assert resp.status_code == 422, resp.text
    [error] = resp.json()["detail"]
    assert error["type"] == "int_type"
    assert error["loc"] == ["body", field]
