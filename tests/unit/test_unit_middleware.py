"""
tests/unit/test_unit_middleware.py — eDB API middleware unit tests

Exercises RateLimitMiddleware (src/edb/api/middleware.py) by calling
dispatch() directly with a fake clock, so no server or sleeping is needed.
"""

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


def _request(ip):
    return Request({"type": "http", "method": "GET", "path": "/", "headers": [], "client": (ip, 1)})


async def _ok(request):
    return Response("ok")


def _send(limiter, ip):
    return asyncio.run(limiter.dispatch(_request(ip), _ok))


def test_limit_is_enforced_per_client(clock):
    limiter = middleware.RateLimitMiddleware(app=None, max_requests=2, window_seconds=60)
    assert [_send(limiter, "1.1.1.1").status_code for _ in range(3)] == [200, 200, 429]
    assert _send(limiter, "2.2.2.2").status_code == 200


def test_clients_idle_for_a_window_are_forgotten(clock):
    limiter = middleware.RateLimitMiddleware(app=None, max_requests=100, window_seconds=60)
    for i in range(50):
        _send(limiter, f"10.0.0.{i}")
    assert len(limiter._requests) == 50

    clock[0] += 61
    _send(limiter, "1.1.1.1")
    assert list(limiter._requests) == ["1.1.1.1"]


def test_setting_the_system_clock_back_does_not_lock_clients_out(clock, monkeypatch):
    limiter = middleware.RateLimitMiddleware(app=None, max_requests=2, window_seconds=60)
    _send(limiter, "1.1.1.1")
    _send(limiter, "1.1.1.1")
    # The wall clock is set back an hour (NTP, a resumed VM); 61 s really pass.
    monkeypatch.setattr(middleware.time, "time", lambda: clock[0] - 3600)
    clock[0] += 61
    assert _send(limiter, "1.1.1.1").status_code == 200


def _wall_clock_set_back_during_the_request(monkeypatch):
    # The first wall-clock read is before the request, the second after it, an
    # hour earlier: the system clock was set back while the request ran.
    wall = iter([5000.0, 1400.0])
    monkeypatch.setattr(middleware.time, "time", lambda: next(wall))


def test_process_time_is_not_negative_when_the_wall_clock_goes_back(clock, monkeypatch):
    _wall_clock_set_back_during_the_request(monkeypatch)
    limiter = middleware.RateLimitMiddleware(app=None, max_requests=10, window_seconds=60)
    assert float(_send(limiter, "1.1.1.1").headers["X-Process-Time"]) >= 0


def test_logged_duration_is_not_negative_when_the_wall_clock_goes_back(clock, monkeypatch, caplog):
    _wall_clock_set_back_during_the_request(monkeypatch)
    logging_middleware = middleware.RequestLoggingMiddleware(app=None)
    with caplog.at_level("INFO", logger="edb.api.middleware"):
        asyncio.run(logging_middleware.dispatch(_request("1.1.1.1"), _ok))
    duration = caplog.records[-1].getMessage().split()[-1]  # "GET / 200 0.000s"
    assert float(duration.rstrip("s")) >= 0
