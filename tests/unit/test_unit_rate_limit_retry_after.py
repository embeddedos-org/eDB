"""A 429 says when the client may try again."""

import asyncio

import pytest
from starlette.requests import Request
from starlette.responses import Response

from edb.api import middleware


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
