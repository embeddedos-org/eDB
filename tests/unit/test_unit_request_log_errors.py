"""The request log has a line for every request, also one that raises."""

import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from edb.api.middleware import RequestLoggingMiddleware


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)

    @app.get("/ok")
    def ok():
        return {}

    @app.get("/missing")
    def missing():
        raise HTTPException(status_code=404)

    @app.get("/bug")
    def bug():
        raise RuntimeError("bug")

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(("path", "status"), [("/ok", 200), ("/missing", 404), ("/bug", 500)])
def test_one_line_each(client, caplog, path, status):
    with caplog.at_level(logging.INFO, logger="edb.api.middleware"):
        assert client.get(path).status_code == status
    lines = [r.getMessage() for r in caplog.records if r.name == "edb.api.middleware"]
    assert len(lines) == 1
    assert lines[0].startswith(f"GET {path} {status} ")
