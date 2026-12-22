"""A 429 says when the client may try again."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

from edb.api import middleware
from edb.api.app import create_app
from edb.config import EDBConfig


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(middleware.time, "monotonic", lambda: now[0])
    return now


def _send(limiter):
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "client": ("1.1.1.1", 1)}

    async def ok(request):
        return Response("ok")

    return asyncio.run(limiter.dispatch(Request(scope), ok))


def test_it_is_when_the_oldest_request_leaves_the_window(clock):
    limiter = middleware.RateLimitMiddleware(app=None, max_requests=2, window_seconds=60)
    _send(limiter)
    clock[0] += 20
    _send(limiter)
    clock[0] += 10.5
    limited = _send(limiter)
    assert (limited.status_code, limited.headers["Retry-After"]) == (429, "30")
    clock[0] += 30
    assert _send(limiter).status_code == 200


def test_a_page_on_another_origin_can_read_it():
    origin = "http://localhost:3000"
    config = EDBConfig(
        db_path=":memory:",
        jwt_secret="test-secret-key-minimum-32-bytes-ok!",
        cors_origins=origin,
        rate_limit_requests=1,
    )
    with TestClient(create_app(config)) as client:
        client.get("/health")
        limited = client.get("/health", headers={"Origin": origin})
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    assert limited.headers["access-control-expose-headers"] == "Retry-After"
