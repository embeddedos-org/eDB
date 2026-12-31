"""Rate limiting middleware for eDB API."""

from __future__ import annotations

import logging
import math
import time
from collections import defaultdict
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse

logger = logging.getLogger("edb.api.middleware")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory rate limiter per client IP."""

    def __init__(self, app: Any, max_requests: int = 100, window_seconds: int = 60) -> None:
        super().__init__(app)
        self._max_requests = max_requests
        self._window = window_seconds
        self._requests: dict[str, list[float]] = defaultdict(list)
        self._last_sweep = 0.0

    def _sweep(self, now: float) -> None:
        """Forget clients with no request inside the window.

        A client's timestamps are only trimmed when it sends another request, so
        without this every client IP ever seen would stay in memory for good.
        """
        stale = [
            ip
            for ip, times in self._requests.items()
            if not times or now - times[-1] >= self._window
        ]
        for ip in stale:
            del self._requests[ip]
        self._last_sweep = now

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        # A monotonic clock: if the system clock is set back, wall-clock
        # timestamps would stay "inside the window" and keep the client locked out.
        now = time.monotonic()
        if now - self._last_sweep >= self._window:
            self._sweep(now)

        self._requests[client_ip] = [t for t in self._requests[client_ip] if now - t < self._window]

        if len(self._requests[client_ip]) >= self._max_requests:
            logger.warning("Rate limit exceeded for %s", client_ip)
            # A place is free once the oldest request leaves the window.
            wait = self._window - (now - self._requests[client_ip][0])
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Try again later."},
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )

        self._requests[client_ip].append(now)

        return await call_next(request)


class ProcessTimeMiddleware(BaseHTTPMiddleware):
    """Adds X-Process-Time, the seconds the request took, to each response."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration = time.monotonic() - start
        response.headers["X-Process-Time"] = f"{duration:.4f}"
        return response


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs all incoming requests."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration = time.monotonic() - start
        logger.info(
            "%s %s %s %.3fs",
            request.method,
            request.url.path,
            response.status_code,
            duration,
        )
        return response
