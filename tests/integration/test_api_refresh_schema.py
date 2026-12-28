"""POST /auth/refresh declares its body."""

def test_the_schema_names_the_field(app_client):
    spec = app_client.get("/openapi.json").json()
    body = spec["paths"]["/auth/refresh"]["post"]["requestBody"]["content"]["application/json"]
    assert body["schema"] == {"$ref": "#/components/schemas/RefreshRequest"}
    field = spec["components"]["schemas"]["RefreshRequest"]["properties"]["refresh_token"]
    assert field["type"] == "string"


def test_the_answers_are_unchanged(app_client):
    for body, status in (({}, 401), ({"refresh_token": "x"}, 401), ({"refresh_token": 1}, 422)):
        assert app_client.post("/auth/refresh", json=body).status_code == status
